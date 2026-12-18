"""Остановка обработки: встреча удаляется, минуты списываются только за уже распознанную речь."""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.db import SessionLocal
from app.models import Meeting, MeetingStatus
from app.services import processing
from tests.test_meetings import create
from tests.test_processing import upload


def minutes_used(client: TestClient, headers: dict) -> int:
    return client.get("/v1/users/me", headers=headers).json()["minutesUsed"]


def set_status(meeting_id: str, status: MeetingStatus, progress: float) -> None:
    with SessionLocal() as db:
        m = db.get(Meeting, uuid.UUID(meeting_id))
        m.status, m.progress = status, progress
        db.commit()


def cancel(client: TestClient, headers: dict, meeting_id: str):  # noqa: ANN201
    return client.post(f"/v1/meetings/{meeting_id}/cancel", headers=headers)


def test_cancel_before_recognition_returns_all_minutes(client: TestClient, auth_headers: dict) -> None:
    before = minutes_used(client, auth_headers)
    m = create(client, auth_headers, duration=600)
    assert minutes_used(client, auth_headers) == before + 10

    r = cancel(client, auth_headers, m["id"])
    assert r.status_code == 200 and r.json() == {"minutesCharged": 0}
    assert minutes_used(client, auth_headers) == before
    assert client.get(f"/v1/meetings/{m['id']}", headers=auth_headers).status_code == 404


@pytest.mark.parametrize(
    ("status", "progress", "charged"),
    [
        (MeetingStatus.UPLOADED, 0.0, 0),
        (MeetingStatus.TRANSCRIBING, 0.0, 0),
        (MeetingStatus.TRANSCRIBING, 0.34, 6),  # распознано 306 с из 900 → 6 минут
        (MeetingStatus.DIARIZING, 0.5, 15),  # всё распознано
        (MeetingStatus.SUMMARIZING, 0.1, 15),
    ],
)
def test_cancel_charges_only_recognized(
    client: TestClient, auth_headers: dict, status: MeetingStatus, progress: float, charged: int
) -> None:
    before = minutes_used(client, auth_headers)
    m = create(client, auth_headers, duration=900)
    set_status(m["id"], status, progress)

    r = cancel(client, auth_headers, m["id"])
    assert r.status_code == 200 and r.json()["minutesCharged"] == charged
    assert minutes_used(client, auth_headers) == before + charged


def test_cannot_cancel_finished(client: TestClient, auth_headers: dict) -> None:
    m = create(client, auth_headers, duration=90)
    upload(client, auth_headers, m["id"])  # в тестах обработка проходит сразу
    r = cancel(client, auth_headers, m["id"])
    assert r.status_code == 409 and r.json()["code"] == "not_processing"


def test_worker_stops_when_meeting_cancelled(
    client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Пока идёт обработка, встречу удалили — следующий шаг замечает это и дальше не работает."""
    m = create(client, auth_headers, duration=90)
    steps: list[str] = []

    def fake_run(meeting, documents, stage_sec, progress):  # noqa: ANN001, ANN202
        progress(MeetingStatus.TRANSCRIBING, 0.5)
        steps.append("первый кусок")
        assert cancel(client, auth_headers, m["id"]).status_code == 200
        progress(MeetingStatus.TRANSCRIBING, 1.0)
        steps.append("второй кусок")  # сюда дойти не должны

    monkeypatch.setattr(processing, "_run_fake", fake_run)
    upload(client, auth_headers, m["id"])
    assert steps == ["первый кусок"]
    assert client.get(f"/v1/meetings/{m['id']}", headers=auth_headers).status_code == 404
