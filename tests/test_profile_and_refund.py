"""Смена имени и почты в профиле; короткая запись не принимается; минуты возвращаются при ошибке обработки."""

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.services import mailer, processing
from app.services.ai.types import AiError
from tests.conftest import register
from tests.test_meetings import create
from tests.test_processing import upload


def me(client: TestClient, headers: dict) -> dict:
    return client.get("/v1/users/me", headers=headers).json()


def test_change_name(client: TestClient, auth_headers: dict) -> None:
    r = client.patch("/v1/users/me", headers=auth_headers, json={"name": "  Анна Смирнова "})
    assert r.status_code == 200 and r.json()["name"] == "Анна Смирнова"
    assert client.patch("/v1/users/me", headers=auth_headers, json={"name": ""}).status_code == 422


def test_change_email_without_verification(
    client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "email_verification", False)
    r = client.post("/v1/users/me/email", headers=auth_headers, json={"email": "Anna.New@example.ru"})
    assert r.status_code == 200
    assert r.json() == {"user": r.json()["user"], "verificationRequired": False}
    assert r.json()["user"]["email"] == "anna.new@example.ru"


def test_change_email_with_code(
    client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "email_verification", True)
    r = client.post("/v1/users/me/email", headers=auth_headers, json={"email": "anna2@example.ru"})
    assert r.status_code == 200 and r.json()["verificationRequired"] is True
    assert me(client, auth_headers)["email"] == "anna@example.ru"  # пока код не введён — почта старая

    code = mailer.last_sent["anna2@example.ru"]
    bad = "000000" if code != "000000" else "111111"
    r = client.post("/v1/users/me/email/confirm", headers=auth_headers, json={"code": bad})
    assert r.status_code == 400 and r.json()["code"] == "invalid_code"
    r = client.post("/v1/users/me/email/confirm", headers=auth_headers, json={"code": code})
    assert r.status_code == 200 and r.json()["email"] == "anna2@example.ru"


def test_change_email_taken(client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "email_verification", False)
    register(client, email="oleg@example.ru", name="Олег")
    r = client.post("/v1/users/me/email", headers=auth_headers, json={"email": "oleg@example.ru"})
    assert r.status_code == 409 and r.json()["code"] == "email_taken"


def test_too_short_recording_rejected(client: TestClient, auth_headers: dict) -> None:
    before = me(client, auth_headers)["minutesUsed"]
    r = client.post(
        "/v1/meetings",
        headers=auth_headers,
        json={"title": "Коротко", "startedAt": "2026-12-07T10:00:00Z", "durationSec": 6},
    )
    assert r.status_code == 422 and r.json()["code"] == "recording_too_short"
    assert me(client, auth_headers)["minutesUsed"] == before


def test_minutes_refunded_when_processing_fails(
    client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(_db, _meeting, _result) -> None:
        raise AiError("Речь не распознана")

    monkeypatch.setattr(processing, "_save_result", boom)
    before = me(client, auth_headers)["minutesUsed"]
    m = create(client, auth_headers, duration=150)
    assert me(client, auth_headers)["minutesUsed"] == before + 3
    upload(client, auth_headers, m["id"])

    st = client.get(f"/v1/meetings/{m['id']}/status", headers=auth_headers).json()
    assert st["status"] == "failed" and st["minutesRefunded"] is True
    assert client.get(f"/v1/meetings/{m['id']}", headers=auth_headers).json()["minutesRefunded"] is True
    assert me(client, auth_headers)["minutesUsed"] == before
