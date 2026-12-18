"""Подтверждение почты кодом, сброс пароля, вход через Яндекс ID (Яндекс подменён)."""

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.services import codes, mailer, oauth


@pytest.fixture
def verification_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "email_verification", True)
    monkeypatch.setattr(codes, "RESEND_COOLDOWN", codes.timedelta(seconds=0))


def reg(client: TestClient, email: str = "new@example.ru", password: str = "password123"):
    return client.post(
        "/v1/auth/register",
        json={
            "name": "Новый",
            "email": email,
            "password": password,
            "consentGiven": True,
            "termsAccepted": True,
        },
    )


def test_register_requires_code_then_logs_in(client: TestClient, verification_on: None) -> None:
    r = reg(client)
    assert r.status_code == 202
    assert r.json() == {"verificationRequired": True, "email": "new@example.ru"}
    code = mailer.last_sent["new@example.ru"]
    assert len(code) == 6 and code.isdigit()

    # Без кода войти нельзя — и сервер заново шлёт код.
    r = client.post("/v1/auth/login", json={"email": "new@example.ru", "password": "password123"})
    assert r.status_code == 403 and r.json()["code"] == "email_not_verified"

    bad = "000000" if code != "000000" else "111111"
    r = client.post("/v1/auth/email/verify", json={"email": "new@example.ru", "code": bad})
    assert r.status_code == 400 and r.json()["code"] == "invalid_code"

    code = mailer.last_sent["new@example.ru"]
    r = client.post("/v1/auth/email/verify", json={"email": "new@example.ru", "code": code})
    assert r.status_code == 200
    assert r.json()["tokens"]["accessToken"]

    r = client.post("/v1/auth/login", json={"email": "new@example.ru", "password": "password123"})
    assert r.status_code == 200


def test_code_attempts_are_limited(client: TestClient, verification_on: None) -> None:
    reg(client)
    for _ in range(codes.MAX_ATTEMPTS):
        client.post("/v1/auth/email/verify", json={"email": "new@example.ru", "code": "999999x"[:6]})
    code = mailer.last_sent["new@example.ru"]
    r = client.post("/v1/auth/email/verify", json={"email": "new@example.ru", "code": code})
    assert r.status_code == 400  # после 5 неудач нужен новый код
    client.post("/v1/auth/email/resend", json={"email": "new@example.ru"})
    r = client.post(
        "/v1/auth/email/verify", json={"email": "new@example.ru", "code": mailer.last_sent["new@example.ru"]}
    )
    assert r.status_code == 200


def test_resend_cooldown(client: TestClient, verification_on: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(codes, "RESEND_COOLDOWN", codes.timedelta(seconds=60))
    reg(client)
    r = client.post("/v1/auth/email/resend", json={"email": "new@example.ru"})
    assert r.status_code == 429 and r.json()["code"] == "too_many_requests"


def test_unverified_registration_can_be_repeated(client: TestClient, verification_on: None) -> None:
    reg(client, password="first-password")
    assert reg(client, password="second-password").status_code == 202
    code = mailer.last_sent["new@example.ru"]
    client.post("/v1/auth/email/verify", json={"email": "new@example.ru", "code": code})
    r = client.post("/v1/auth/login", json={"email": "new@example.ru", "password": "second-password"})
    assert r.status_code == 200
    assert reg(client).status_code == 409  # подтверждённую почту занять нельзя


def test_password_reset(client: TestClient, verification_on: None) -> None:
    reg(client)
    client.post(
        "/v1/auth/email/verify", json={"email": "new@example.ru", "code": mailer.last_sent["new@example.ru"]}
    )
    old = client.post("/v1/auth/login", json={"email": "new@example.ru", "password": "password123"}).json()

    assert client.post("/v1/auth/password/forgot", json={"email": "nobody@example.ru"}).status_code == 204
    assert client.post("/v1/auth/password/forgot", json={"email": "new@example.ru"}).status_code == 204
    code = mailer.last_sent["new@example.ru"]
    r = client.post(
        "/v1/auth/password/reset",
        json={"email": "new@example.ru", "code": code, "newPassword": "brand-new-pass"},
    )
    assert r.status_code == 200
    assert (
        client.post("/v1/auth/login", json={"email": "new@example.ru", "password": "password123"}).status_code
        == 401
    )
    assert (
        client.post(
            "/v1/auth/login", json={"email": "new@example.ru", "password": "brand-new-pass"}
        ).status_code
        == 200
    )
    # Старые сессии после сброса не работают.
    r = client.post("/v1/auth/refresh", json={"refreshToken": old["tokens"]["refreshToken"]})
    assert r.status_code == 401


# ---------------------------------------------------------------- Яндекс ID


@pytest.fixture
def providers_on(monkeypatch: pytest.MonkeyPatch) -> dict:
    s = get_settings()
    monkeypatch.setattr(s, "yandex_client_id", "abc")
    monkeypatch.setattr(s, "yandex_client_secret", "secret")
    monkeypatch.setattr(s, "public_base_url", "https://example.org/protokol")
    who = {"user": oauth.ExternalUser("ya-1", "Анна Смирнова", "anna@example.ru")}
    monkeypatch.setattr(oauth, "_fetch_user", lambda **_k: who["user"])
    return who


def oauth_login(client: TestClient, provider: str = "yandex") -> dict:
    r = client.get(f"/v1/auth/oauth/{provider}/start", follow_redirects=False)
    assert r.status_code == 302
    location = r.headers["location"]
    state = location.split("state=")[1].split("&")[0]
    assert "redirect_uri=https%3A%2F%2Fexample.org%2Fprotokol%2Fv1%2Fauth%2Foauth%2F" in location
    assert "code_challenge_method=S256" in location
    page = client.get(f"/v1/auth/oauth/{provider}/callback", params={"code": "c", "state": state})
    assert page.status_code == 200
    target = page.text.split('href="')[1].split('"')[0].replace("&amp;", "&")
    assert target.startswith("protokol://auth?code=")
    one_time = target.split("code=")[1]
    r = client.post("/v1/auth/oauth/exchange", json={"code": one_time})
    assert r.status_code == 200, r.text
    # Одноразовый код второй раз не работает.
    assert client.post("/v1/auth/oauth/exchange", json={"code": one_time}).status_code == 401
    return r.json()


def test_providers_endpoint(client: TestClient, providers_on: dict) -> None:
    assert client.get("/v1/auth/providers").json() == {"email": True, "yandex": True}


def test_providers_disabled_by_default(client: TestClient) -> None:
    assert client.get("/v1/auth/providers").json() == {"email": True, "yandex": False}
    assert client.get("/v1/auth/oauth/yandex/start", follow_redirects=False).status_code == 404
    # других способов входа нет
    assert client.get("/v1/auth/oauth/vk/start", follow_redirects=False).status_code == 404


def test_yandex_login_creates_user_and_reuses_it(client: TestClient, providers_on: dict) -> None:
    first = oauth_login(client)
    assert first["user"]["name"] == "Анна Смирнова" and first["user"]["email"] == "anna@example.ru"
    second = oauth_login(client)
    assert second["user"]["id"] == first["user"]["id"]


def test_oauth_links_to_existing_email_account(client: TestClient, providers_on: dict) -> None:
    from tests.conftest import register

    existing = register(client, email="anna@example.ru", name="Анна")
    via_yandex = oauth_login(client, "yandex")
    assert via_yandex["user"]["id"] == existing["user"]["id"]


def test_oauth_takeover_of_unverified_email_is_blocked(
    client: TestClient, providers_on: dict, verification_on: None
) -> None:
    # Злоумышленник регистрирует чужую почту, но подтвердить её не может.
    reg(client, email="anna@example.ru", password="attacker-pass")
    oauth_login(client)  # настоящая Анна входит через Яндекс
    r = client.post("/v1/auth/login", json={"email": "anna@example.ru", "password": "attacker-pass"})
    assert r.status_code == 401


def test_yandex_without_email(client: TestClient, providers_on: dict) -> None:
    providers_on["user"] = oauth.ExternalUser("ya-2", "Олег", None)
    data = oauth_login(client)
    assert data["user"]["email"] is None and data["user"]["name"] == "Олег"


def test_oauth_bad_state_returns_error_to_app(client: TestClient, providers_on: dict) -> None:
    page = client.get("/v1/auth/oauth/yandex/callback", params={"code": "c", "state": "forged"})
    assert "protokol://auth?error=" in page.text


def test_undeliverable_address_gives_clear_error_and_no_dangling_user(
    client: TestClient, verification_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    import smtplib

    def refuse(email, code, purpose):  # noqa: ANN001
        raise smtplib.SMTPRecipientsRefused({email: (550, b"non-local recipient verification failed")})

    monkeypatch.setattr(mailer, "_send", refuse)
    r = reg(client, email="typo@example.ru")
    assert r.status_code == 422 and r.json()["code"] == "email_undeliverable"

    monkeypatch.undo()
    monkeypatch.setattr(get_settings(), "email_verification", True)
    assert reg(client, email="typo@example.ru").status_code == 202  # регистрация не зависла


def test_mail_server_down_gives_503(
    client: TestClient, verification_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(email, code, purpose):  # noqa: ANN001
        raise OSError("connection timed out")

    monkeypatch.setattr(mailer, "_send", down)
    r = reg(client)
    assert r.status_code == 503 and r.json()["code"] == "mail_unavailable"


def test_hourly_mail_cap(client: TestClient, verification_on: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "mail_per_hour", 2)
    monkeypatch.setattr(mailer, "_sent_times", mailer.deque())
    assert reg(client, email="a@example.ru").status_code == 202
    assert reg(client, email="b@example.ru").status_code == 202
    r = reg(client, email="c@example.ru")
    assert r.status_code == 503 and r.json()["code"] == "mail_unavailable"
