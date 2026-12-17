import io
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

NOW = datetime(2026, 11, 17, 10, 0, tzinfo=UTC)


def create(
    client: TestClient, headers: dict, title: str = "Планёрка", days_ago: int = 0, duration: int = 600
):
    r = client.post(
        "/v1/meetings",
        headers=headers,
        json={
            "title": title,
            "startedAt": (NOW - timedelta(days=days_ago)).isoformat(),
            "durationSec": duration,
            "marks": [12000, 3000],
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_create_meeting(client: TestClient, auth_headers: dict) -> None:
    m = create(client, auth_headers)
    assert m["status"] == "uploading"
    assert m["marks"] == [3000, 12000]
    assert m["speakers"] == []
    assert m["summary"] is None
    me = client.get("/v1/users/me", headers=auth_headers).json()
    assert me["minutesUsed"] == 10


def test_create_meeting_over_limit(client: TestClient, auth_headers: dict) -> None:
    r = client.post(
        "/v1/meetings",
        headers=auth_headers,
        json={"title": "Долгая", "startedAt": NOW.isoformat(), "durationSec": 301 * 60},
    )
    assert r.status_code == 403
    assert r.json()["code"] == "minutes_limit_exceeded"


def test_list_sorted_filtered_and_paginated(client: TestClient, auth_headers: dict) -> None:
    create(client, auth_headers, "Старая", days_ago=5)
    create(client, auth_headers, "Средняя", days_ago=2)
    create(client, auth_headers, "Новая планёрка", days_ago=0)

    r = client.get("/v1/meetings", headers=auth_headers)
    assert [m["title"] for m in r.json()["items"]] == ["Новая планёрка", "Средняя", "Старая"]
    assert r.json()["nextCursor"] is None

    r = client.get("/v1/meetings", headers=auth_headers, params={"q": "планёрка"})
    assert [m["title"] for m in r.json()["items"]] == ["Новая планёрка"]

    r = client.get("/v1/meetings", headers=auth_headers, params={"status": "processing"})
    assert len(r.json()["items"]) == 3
    r = client.get("/v1/meetings", headers=auth_headers, params={"status": "ready"})
    assert r.json()["items"] == []

    page1 = client.get("/v1/meetings", headers=auth_headers, params={"limit": 2}).json()
    assert [m["title"] for m in page1["items"]] == ["Новая планёрка", "Средняя"]
    assert page1["nextCursor"]
    page2 = client.get(
        "/v1/meetings", headers=auth_headers, params={"limit": 2, "cursor": page1["nextCursor"]}
    ).json()
    assert [m["title"] for m in page2["items"]] == ["Старая"]
    assert page2["nextCursor"] is None


def test_meetings_are_private(client: TestClient, auth_headers: dict) -> None:
    from tests.conftest import register

    m = create(client, auth_headers)
    other = register(client, email="oleg@example.ru", name="Олег")
    other_headers = {"Authorization": f"Bearer {other['tokens']['accessToken']}"}
    assert client.get(f"/v1/meetings/{m['id']}", headers=other_headers).status_code == 404
    assert client.get("/v1/meetings", headers=other_headers).json()["items"] == []


def test_rename_and_delete(client: TestClient, auth_headers: dict) -> None:
    m = create(client, auth_headers)
    r = client.patch(f"/v1/meetings/{m['id']}", headers=auth_headers, json={"title": "Новое имя"})
    assert r.status_code == 200
    assert r.json()["title"] == "Новое имя"
    assert client.delete(f"/v1/meetings/{m['id']}", headers=auth_headers).status_code == 204
    assert client.get(f"/v1/meetings/{m['id']}", headers=auth_headers).status_code == 404


def test_upload_audio_and_status(client: TestClient, auth_headers: dict, monkeypatch) -> None:  # noqa: ANN001
    # Здесь проверяем только загрузку, обработку выключаем.
    monkeypatch.setattr("app.api.meetings.enqueue_processing", lambda _id: None)
    m = create(client, auth_headers)
    r = client.post(
        f"/v1/meetings/{m['id']}/audio",
        headers=auth_headers,
        files={"file": ("rec.m4a", io.BytesIO(b"\x00" * 1024), "audio/mp4")},
    )
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "uploaded"
    assert r.json()["meetingId"] == m["id"]

    st = client.get(f"/v1/meetings/{m['id']}/status", headers=auth_headers).json()
    assert st["status"] == "uploaded"
    assert 0.0 <= st["progress"] <= 1.0

    # Повторная загрузка отклоняется
    r = client.post(
        f"/v1/meetings/{m['id']}/audio",
        headers=auth_headers,
        files={"file": ("rec.m4a", io.BytesIO(b"\x00"), "audio/mp4")},
    )
    assert r.status_code == 409
    assert r.json()["code"] == "audio_already_uploaded"


def test_upload_rejects_wrong_type(client: TestClient, auth_headers: dict) -> None:
    m = create(client, auth_headers)
    r = client.post(
        f"/v1/meetings/{m['id']}/audio",
        headers=auth_headers,
        files={"file": ("rec.txt", io.BytesIO(b"hello"), "text/plain")},
    )
    assert r.status_code == 415
    assert r.json()["code"] == "unsupported_media_type"
    assert client.get(f"/v1/meetings/{m['id']}", headers=auth_headers).json()["status"] == "uploading"


def test_upload_rejects_too_large(client: TestClient, auth_headers: dict, monkeypatch) -> None:  # noqa: ANN001
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "max_upload_mb", 0)
    m = create(client, auth_headers)
    r = client.post(
        f"/v1/meetings/{m['id']}/audio",
        headers=auth_headers,
        files={"file": ("rec.wav", io.BytesIO(b"\x00" * 10), "audio/wav")},
    )
    assert r.status_code == 413
    assert r.json()["code"] == "file_too_large"


def test_upload_accepts_mp3_and_detects_by_extension(
    client: TestClient, auth_headers: dict, monkeypatch
) -> None:  # noqa: ANN001
    monkeypatch.setattr("app.api.meetings.enqueue_processing", lambda *_a, **_k: None)
    m = create(client, auth_headers)
    r = client.post(
        f"/v1/meetings/{m['id']}/audio",
        headers=auth_headers,
        files={"file": ("запись.mp3", io.BytesIO(b"ID3" + b"\x00" * 100), "audio/mpeg")},
    )
    assert r.status_code == 202, r.text

    m2 = create(client, auth_headers)
    r = client.post(
        f"/v1/meetings/{m2['id']}/audio",
        headers=auth_headers,
        files={"file": ("voice.flac", io.BytesIO(b"fLaC" + b"\x00" * 100), "application/octet-stream")},
    )
    assert r.status_code == 202, r.text


def test_minutes_reset_in_new_month(client: TestClient, auth_headers: dict) -> None:
    import uuid as _uuid

    from app.core.db import SessionLocal
    from app.models import User

    create(client, auth_headers, duration=600)  # 10 минут
    me = client.get("/v1/users/me", headers=auth_headers).json()
    assert me["minutesUsed"] == 10 and me["minutesLimit"] == 300

    db = SessionLocal()
    user = db.get(User, _uuid.UUID(me["id"]))
    user.minutes_period = "2000-01"  # как будто счётчик остался с прошлого месяца
    db.commit()
    db.close()

    assert client.get("/v1/users/me", headers=auth_headers).json()["minutesUsed"] == 0
    create(client, auth_headers, duration=600)  # снова можно
