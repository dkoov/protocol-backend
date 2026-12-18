from fastapi.testclient import TestClient

from app.admin.make_admin import main as make_admin
from app.main import app
from tests.test_transcript_tasks import ready_meeting


def login(client: TestClient, email: str = "anna@example.ru", password: str = "password123"):
    return client.post("/admin/login", data={"username": email, "password": password}, follow_redirects=False)


def test_admin_requires_login(client: TestClient, auth_headers: dict) -> None:
    r = client.get("/admin/user/list", follow_redirects=False)
    assert r.status_code in (302, 303, 307)
    assert "/admin/login" in r.headers["location"]
    # обычный пользователь с верным паролем не входит
    assert login(client).status_code == 400
    assert client.get("/admin/user/list", follow_redirects=False).status_code in (302, 303, 307)


def test_admin_pages(client: TestClient, auth_headers: dict) -> None:
    m = ready_meeting(client, auth_headers, title="Секретная планёрка")
    assert make_admin(["ANNA@example.ru"]) == 0
    assert login(client, password="wrong").status_code == 400
    assert login(client).status_code in (302, 303)

    users = client.get("/admin/user/list")
    assert users.status_code == 200 and "anna@example.ru" in users.text and "Пользователи" in users.text
    meetings = client.get("/admin/meeting/list")
    assert meetings.status_code == 200 and "Секретная планёрка" in meetings.text
    # содержимое встречи (итоги) админу не показывается
    details = client.get(f"/admin/meeting/details/{m['id']}")
    assert details.status_code == 200
    assert m["summary"]["overview"][:40] not in details.text
    assert client.get("/admin/payment/list").status_code == 200
    stats = client.get("/admin/")
    assert stats.status_code == 200 and "Часов записей" in stats.text

    # сняли права — доступ пропал сразу, даже с открытой сессией
    assert make_admin(["anna@example.ru", "--remove"]) == 0
    assert client.get("/admin/user/list", follow_redirects=False).status_code in (302, 303, 307)


def test_make_admin_unknown() -> None:
    assert make_admin(["nobody@example.ru"]) == 1
    assert make_admin([]) == 2


def test_admin_behind_prefix(auth_headers: dict) -> None:
    """На сервере API живёт под /protokol — ссылки админки должны это учитывать."""
    # TestClient, как и uvicorn --root-path, ждёт путь вместе с префиксом
    with TestClient(app, root_path="/protokol") as c:
        page = c.get("/protokol/admin/login")
        assert page.status_code == 200
        assert "/protokol/admin/statics/" in page.text


def test_admin_login_rate_limit(client: TestClient, auth_headers: dict) -> None:
    from app import admin

    admin._failures.clear()
    make_admin(["anna@example.ru"])
    for _ in range(admin.MAX_FAILURES):
        assert login(client, password="wrong").status_code == 400
    # теперь даже верный пароль не пускает, пока не пройдёт 15 минут
    assert login(client).status_code == 400
    admin._failures.clear()
    assert login(client).status_code in (302, 303)


def test_admin_sends_password_reset(client: TestClient, auth_headers: dict) -> None:
    from app.core.db import SessionLocal
    from app.models import User
    from app.services import mailer

    make_admin(["anna@example.ru"])
    assert login(client).status_code in (302, 303)
    with SessionLocal() as db:
        user_id = db.query(User).filter_by(email="anna@example.ru").one().id
    mailer.last_sent.clear()
    r = client.get(f"/admin/user/action/send-password-reset?pks={user_id}", follow_redirects=False)
    assert r.status_code == 303
    assert "anna@example.ru" in mailer.last_sent


def test_legal_pages(client: TestClient) -> None:
    for path, words in [("/legal/privacy", "Нидерланды"), ("/legal/terms", "20 минут")]:
        r = client.get(path)
        assert r.status_code == 200 and words in r.text


def test_admin_changes_email_for_recovery(client: TestClient, auth_headers: dict) -> None:
    from app.core.db import SessionLocal
    from app.models import User
    from tests.conftest import register

    register(client, email="oleg@example.ru", name="Олег")
    make_admin(["anna@example.ru"])
    assert login(client).status_code in (302, 303)
    with SessionLocal() as db:
        anna_id = db.query(User).filter_by(email="anna@example.ru").one().id

    def save(email: str):
        form = {"name": "Анна", "email": email, "minutes_limit": "15", "bonus_minutes": "0", "is_admin": "y"}
        return client.post(f"/admin/user/edit/{anna_id}", data=form, follow_redirects=False)

    taken = save("oleg@example.ru")
    assert taken.status_code == 400 and "уже занята" in taken.text
    assert save(" Anna.New@Example.ru ").status_code in (302, 303)
    with SessionLocal() as db:
        anna = db.get(User, anna_id)
        assert anna.email == "anna.new@example.ru" and anna.email_verified
