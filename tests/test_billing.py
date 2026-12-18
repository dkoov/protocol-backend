import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.models import User
from app.models.common import utcnow
from app.services import billing
from tests.conftest import register


def set_limit(email: str, limit: int, used: int = 0) -> None:
    with SessionLocal() as db:
        user = db.query(User).filter_by(email=email).one()
        user.minutes_limit, user.minutes_used = limit, used
        db.commit()


def new_meeting(client: TestClient, headers: dict, minutes: int):
    return client.post(
        "/v1/meetings",
        headers=headers,
        json={"title": "Встреча", "startedAt": "2026-11-27T10:00:00Z", "durationSec": minutes * 60},
    )


def buy(client: TestClient, headers: dict, product: str, action: str = "pay") -> dict:
    payment = client.post("/v1/billing/payments", headers=headers, json={"productId": product}).json()
    assert payment["status"] == "pending"
    path = payment["confirmationUrl"].split("/v1/", 1)[1]
    page = client.get(f"/v1/{path}")
    assert page.status_code == 200 and "Учебная оплата" in page.text
    done = client.post(f"/v1/{path}", data={"action": action}, follow_redirects=True)
    assert done.status_code == 200
    assert ("Оплата прошла" if action == "pay" else "Оплата отменена") in done.text
    assert "protokol://billing?payment=" in done.text
    return client.get(f"/v1/billing/payments/{payment['id']}", headers=headers).json()


def me(client: TestClient, headers: dict) -> dict:
    return client.get("/v1/users/me", headers=headers).json()


def test_products(client: TestClient, auth_headers: dict) -> None:
    r = client.get("/v1/billing/products", headers=auth_headers).json()
    assert r["provider"] == "test"
    assert {p["id"] for p in r["items"]} == {"pro_month", "pack_60", "pack_300"}
    pro = next(p for p in r["items"] if p["id"] == "pro_month")
    assert pro == {
        "id": "pro_month",
        "kind": "subscription",
        "title": "Про на 30 дней",
        "description": pro["description"],
        "priceRub": 299,
        "minutes": 300,
        "days": 30,
    }


def test_monthly_then_bonus_minutes(client: TestClient, auth_headers: dict) -> None:
    set_limit("anna@example.ru", 15)
    assert new_meeting(client, auth_headers, 10).status_code == 201
    r = new_meeting(client, auth_headers, 10)
    assert r.status_code == 403
    assert r.json()["code"] == "minutes_limit_exceeded"
    assert "Тарифы и минуты" in r.json()["message"]

    paid = buy(client, auth_headers, "pack_60")
    assert paid["status"] == "succeeded" and paid["paidAt"]
    assert me(client, auth_headers)["bonusMinutes"] == 60

    # 5 месячных осталось, ещё 5 — из купленных
    assert new_meeting(client, auth_headers, 10).status_code == 201
    u = me(client, auth_headers)
    assert (u["minutesUsed"], u["minutesLimit"], u["bonusMinutes"], u["plan"]) == (15, 15, 55, "free")


def test_pro_extends_and_raises_limit(client: TestClient, auth_headers: dict) -> None:
    set_limit("anna@example.ru", 15, used=15)
    buy(client, auth_headers, "pro_month")
    u = me(client, auth_headers)
    assert (u["plan"], u["minutesLimit"]) == ("pro", 300)
    first_until = u["proUntil"]
    assert new_meeting(client, auth_headers, 60).status_code == 201

    buy(client, auth_headers, "pro_month")  # продление считается от конца текущего «Про»
    with SessionLocal() as db:
        user = db.query(User).filter_by(email="anna@example.ru").one()
        assert user.pro_until - utcnow() > timedelta(days=59)
    assert me(client, auth_headers)["proUntil"] > first_until

    with SessionLocal() as db:  # «Про» закончился — снова бесплатный лимит
        user = db.query(User).filter_by(email="anna@example.ru").one()
        user.pro_until = utcnow() - timedelta(minutes=1)
        db.commit()
    assert (me(client, auth_headers)["plan"], me(client, auth_headers)["minutesLimit"]) == ("free", 15)


def test_cancel_and_double_submit(client: TestClient, auth_headers: dict) -> None:
    canceled = buy(client, auth_headers, "pack_300", action="cancel")
    assert canceled["status"] == "canceled"
    assert me(client, auth_headers)["bonusMinutes"] == 0

    payment = client.post("/v1/billing/payments", headers=auth_headers, json={"productId": "pack_60"}).json()
    path = payment["confirmationUrl"].split("/v1/", 1)[1]
    for _ in range(3):  # повторное нажатие «Оплатить» не начисляет минуты второй раз
        client.post(f"/v1/{path}", data={"action": "pay"})
    assert me(client, auth_headers)["bonusMinutes"] == 60


def test_payment_errors(client: TestClient, auth_headers: dict) -> None:
    r = client.post("/v1/billing/payments", headers=auth_headers, json={"productId": "gold"})
    assert r.status_code == 404
    payment = client.post("/v1/billing/payments", headers=auth_headers, json={"productId": "pack_60"}).json()
    other = register(client, email="oleg@example.ru", name="Олег")
    foreign = {"Authorization": f"Bearer {other['tokens']['accessToken']}"}
    assert client.get(f"/v1/billing/payments/{payment['id']}", headers=foreign).status_code == 404
    assert client.get(f"/v1/billing/checkout/{uuid.uuid4()}").status_code == 404
    assert client.get("/v1/billing/products").status_code == 401


@pytest.fixture
def yookassa(monkeypatch: pytest.MonkeyPatch) -> dict:
    """ЮKassa без сети: запоминаем созданные платежи, статус меняем вручную."""
    state: dict = {"status": "pending", "created": []}
    monkeypatch.setattr(get_settings(), "billing_provider", "yookassa")

    def fake_create(payment, product, return_url):  # noqa: ANN001, ANN202
        state["created"].append((product.price_rub, return_url))
        return "yk-123", "https://yoomoney.ru/checkout/payments/v2/contract?orderId=yk-123"

    monkeypatch.setattr(billing, "_yookassa_create", fake_create)
    monkeypatch.setattr(billing, "_yookassa_status", lambda pid: billing.PaymentStatus(state["status"]))
    return state


def test_yookassa_flow(client: TestClient, auth_headers: dict, yookassa: dict) -> None:
    payment = client.post("/v1/billing/payments", headers=auth_headers, json={"productId": "pack_300"}).json()
    assert payment["confirmationUrl"].startswith("https://yoomoney.ru/")
    assert yookassa["created"][0][0] == 349
    assert yookassa["created"][0][1].endswith(f"/v1/billing/return/{payment['id']}")
    # учебная страница при ЮKassa закрыта
    assert client.get(f"/v1/billing/checkout/{payment['id']}").status_code == 404

    # пока ЮKassa говорит «ждём» — ничего не начисляем
    assert (
        client.get(f"/v1/billing/payments/{payment['id']}", headers=auth_headers).json()["status"]
        == "pending"
    )
    assert "Ждём подтверждения" in client.get(f"/v1/billing/return/{payment['id']}").text

    # уведомление: статус берём у ЮKassa, а не из тела
    yookassa["status"] = "succeeded"
    fake_body = {"event": "payment.succeeded", "object": {"id": "yk-123", "status": "canceled"}}
    assert client.post("/v1/billing/yookassa/notifications", json=fake_body).json() == {"ok": True}
    assert me(client, auth_headers)["bonusMinutes"] == 300
    # повторное уведомление и опрос не начисляют второй раз
    client.post("/v1/billing/yookassa/notifications", json=fake_body)
    assert (
        client.get(f"/v1/billing/payments/{payment['id']}", headers=auth_headers).json()["status"]
        == "succeeded"
    )
    assert me(client, auth_headers)["bonusMinutes"] == 300
    assert client.post("/v1/billing/yookassa/notifications", content=b"oops").json() == {"ok": False}
