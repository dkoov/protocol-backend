from fastapi.testclient import TestClient

from tests.conftest import register


def test_register_returns_user_and_tokens(client: TestClient) -> None:
    data = register(client)
    assert data["user"]["email"] == "anna@example.ru"
    assert data["user"]["minutesUsed"] == 0
    assert data["user"]["minutesLimit"] > 0
    assert data["tokens"]["accessToken"]
    assert data["tokens"]["refreshToken"]


def test_register_requires_consent(client: TestClient) -> None:
    r = client.post(
        "/v1/auth/register",
        json={
            "name": "Анна",
            "email": "a@example.ru",
            "password": "password123",
            "consentGiven": False,
            "termsAccepted": False,
        },
    )
    assert r.status_code == 422
    assert r.json()["code"] == "validation_error"
    assert [d["field"] for d in r.json()["details"]] == ["consentGiven", "termsAccepted"]
    # одной галочки мало
    r = client.post(
        "/v1/auth/register",
        json={
            "name": "Анна",
            "email": "a@example.ru",
            "password": "password123",
            "consentGiven": True,
            "termsAccepted": False,
        },
    )
    assert [d["field"] for d in r.json()["details"]] == ["termsAccepted"]


def test_register_duplicate_email(client: TestClient) -> None:
    register(client)
    r = client.post(
        "/v1/auth/register",
        json={
            "name": "Анна",
            "email": "ANNA@example.ru",
            "password": "password123",
            "consentGiven": True,
            "termsAccepted": True,
        },
    )
    assert r.status_code == 409
    assert r.json()["code"] == "email_taken"


def test_validation_error_format(client: TestClient) -> None:
    r = client.post("/v1/auth/register", json={"name": "", "email": "not-an-email", "password": "short"})
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "validation_error"
    fields = {d["field"] for d in body["details"]}
    assert {"name", "email", "password", "consentGiven", "termsAccepted"} <= fields


def test_login_and_me(client: TestClient) -> None:
    register(client)
    r = client.post("/v1/auth/login", json={"email": "anna@example.ru", "password": "password123"})
    assert r.status_code == 200
    token = r.json()["tokens"]["accessToken"]
    me = client.get("/v1/users/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["name"] == "Анна"


def test_login_wrong_password(client: TestClient) -> None:
    register(client)
    r = client.post("/v1/auth/login", json={"email": "anna@example.ru", "password": "wrong-password"})
    assert r.status_code == 401
    assert r.json()["code"] == "invalid_credentials"


def test_me_without_token(client: TestClient) -> None:
    r = client.get("/v1/users/me")
    assert r.status_code == 401
    assert r.json()["code"] == "unauthorized"


def test_refresh_rotates_token(client: TestClient) -> None:
    old = register(client)["tokens"]["refreshToken"]
    r = client.post("/v1/auth/refresh", json={"refreshToken": old})
    assert r.status_code == 200
    new = r.json()["refreshToken"]
    assert new != old
    # Старый refresh-токен больше не работает
    r2 = client.post("/v1/auth/refresh", json={"refreshToken": old})
    assert r2.status_code == 401


def test_logout_revokes_refresh(client: TestClient) -> None:
    tokens = register(client)["tokens"]
    headers = {"Authorization": f"Bearer {tokens['accessToken']}"}
    r = client.post("/v1/auth/logout", json={"refreshToken": tokens["refreshToken"]}, headers=headers)
    assert r.status_code == 204
    r2 = client.post("/v1/auth/refresh", json={"refreshToken": tokens["refreshToken"]})
    assert r2.status_code == 401


def test_delete_account(client: TestClient, auth_headers: dict[str, str]) -> None:
    r = client.delete("/v1/users/me", headers=auth_headers)
    assert r.status_code == 204
    assert client.get("/v1/users/me", headers=auth_headers).status_code == 401
    r2 = client.post("/v1/auth/login", json={"email": "anna@example.ru", "password": "password123"})
    assert r2.status_code == 401


def test_consent_time_is_recorded(client: TestClient) -> None:
    from app.core.db import SessionLocal
    from app.models import User

    register(client)
    with SessionLocal() as db:
        assert db.query(User).filter_by(email="anna@example.ru").one().consented_at is not None
