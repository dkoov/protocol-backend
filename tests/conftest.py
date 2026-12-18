import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Настройки должны быть выставлены до импорта приложения: engine создаётся при импорте.
_tmp = Path(tempfile.mkdtemp(prefix="protokol-test-"))
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_tmp / 'test.db'}")
os.environ["STORAGE_DIR"] = str(_tmp / "storage")
os.environ["QUEUE_BACKEND"] = "sync"
os.environ["FAKE_STAGE_SEC"] = "0"
os.environ["JWT_SECRET"] = "test-secret-test-secret-test-secret-32"
# Тесты никогда не ходят в настоящую нейросеть, даже если в backend/.env лежит ключ.
os.environ["AI_PROVIDER"] = "fake"
os.environ["BILLING_PROVIDER"] = "test"
os.environ["OPENROUTER_API_KEY"] = ""
# В тестах создаётся много встреч по 10 минут — даём запас; лимит проверяется отдельно.
os.environ["DEFAULT_MINUTES_LIMIT"] = "300"
# Подтверждение почты проверяется отдельно в test_auth_email.py.
os.environ["EMAIL_VERIFICATION"] = "false"
os.environ["MAIL_PER_HOUR"] = "100000"
os.environ["SMTP_HOST"] = ""
os.environ["YANDEX_CLIENT_ID"] = ""

from app.core.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_db() -> Iterator[None]:
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


def register(client: TestClient, email: str = "anna@example.ru", name: str = "Анна") -> dict:
    r = client.post(
        "/v1/auth/register",
        json={
            "name": name,
            "email": email,
            "password": "password123",
            "consentGiven": True,
            "termsAccepted": True,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def auth_headers(client: TestClient) -> dict[str, str]:
    data = register(client)
    return {"Authorization": f"Bearer {data['tokens']['accessToken']}"}
