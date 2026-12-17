import io
import uuid

import pytest
from fastapi.testclient import TestClient

from app.services import processing
from app.services.ai.types import AiError
from tests.test_meetings import create


def upload(client: TestClient, headers: dict, meeting_id: str) -> dict:
    r = client.post(
        f"/v1/meetings/{meeting_id}/audio",
        headers=headers,
        files={"file": ("rec.m4a", io.BytesIO(b"\x00" * 64), "audio/mp4")},
    )
    assert r.status_code == 202, r.text
    return r.json()


def test_fake_pipeline_fills_meeting(client: TestClient, auth_headers: dict) -> None:
    m = create(client, auth_headers, duration=90)
    upload(client, auth_headers, m["id"])

    # В тестах очередь синхронная: к концу запроса обработка уже прошла.
    st = client.get(f"/v1/meetings/{m['id']}/status", headers=auth_headers).json()
    assert st["status"] == "ready"
    assert st["progress"] == 1.0
    assert st["error"] is None

    full = client.get(f"/v1/meetings/{m['id']}", headers=auth_headers).json()
    assert full["status"] == "ready"
    assert [s["id"] for s in full["speakers"]] == ["spk_0", "spk_1", "spk_2"]
    assert full["summary"]["overview"]
    assert len(full["summary"]["decisions"]) == 3

    lst = client.get("/v1/meetings", headers=auth_headers, params={"status": "ready"}).json()
    assert [x["id"] for x in lst["items"]] == [m["id"]]


def test_pipeline_failure_sets_failed_status(
    client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(_db, _meeting, _result) -> None:
        raise AiError("Нейросеть недоступна")

    monkeypatch.setattr(processing, "_save_result", boom)
    m = create(client, auth_headers)
    upload(client, auth_headers, m["id"])

    st = client.get(f"/v1/meetings/{m['id']}/status", headers=auth_headers).json()
    assert st["status"] == "failed"
    assert st["error"] == "Нейросеть недоступна"
    full = client.get(f"/v1/meetings/{m['id']}", headers=auth_headers).json()
    assert full["summary"] is None


def test_unexpected_error_is_not_shown_to_user(
    client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(_db, _meeting, _result) -> None:
        raise RuntimeError("psycopg: connection refused at 10.0.0.5")

    monkeypatch.setattr(processing, "_save_result", boom)
    m = create(client, auth_headers)
    upload(client, auth_headers, m["id"])
    st = client.get(f"/v1/meetings/{m['id']}/status", headers=auth_headers).json()
    assert st["status"] == "failed"
    assert st["error"] == "Внутренняя ошибка обработки"


def test_process_skips_meeting_without_audio(client: TestClient, auth_headers: dict) -> None:
    m = create(client, auth_headers)
    processing.process_meeting(m["id"])  # статус uploading — ничего не делаем
    st = client.get(f"/v1/meetings/{m['id']}/status", headers=auth_headers).json()
    assert st["status"] == "uploading"


def test_interrupted_processing_is_resumed(client: TestClient, auth_headers: dict) -> None:
    from app.core.db import SessionLocal
    from app.models import Meeting, MeetingStatus
    from app.services.queue import resume_interrupted_processing

    m = create(client, auth_headers)
    upload(client, auth_headers, m["id"])  # в тестах обработка синхронная — уже ready
    db = SessionLocal()
    meeting = db.get(Meeting, uuid.UUID(m["id"]))
    meeting.status = MeetingStatus.DIARIZING  # как будто сервер упал посреди обработки
    meeting.summary_overview = None
    for s in list(meeting.segments) + list(meeting.speakers) + list(meeting.tasks):
        db.delete(s)
    db.commit()
    db.close()

    assert resume_interrupted_processing() == 1
    st = client.get(f"/v1/meetings/{m['id']}/status", headers=auth_headers).json()
    assert st["status"] == "ready"


def test_audio_deleted_after_success_kept_after_failure(
    client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pathlib import Path

    from app.core.config import get_settings

    m = create(client, auth_headers)
    upload(client, auth_headers, m["id"])
    user_dir = get_settings().storage_dir
    assert not list(Path(user_dir).rglob(f"{m['id']}.*"))  # обработано — аудио удалено

    def boom(_db, _meeting, _result) -> None:
        raise AiError("Нейросеть недоступна")

    monkeypatch.setattr(processing, "_save_result", boom)
    m2 = create(client, auth_headers)
    upload(client, auth_headers, m2["id"])
    assert list(Path(user_dir).rglob(f"{m2['id']}.*"))  # упало — аудио осталось для повтора


def test_keep_audio_setting(client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    from pathlib import Path

    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "keep_audio", True)
    m = create(client, auth_headers)
    upload(client, auth_headers, m["id"])
    assert list(Path(get_settings().storage_dir).rglob(f"{m['id']}.*"))
