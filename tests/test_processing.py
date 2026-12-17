import io

import pytest
from fastapi.testclient import TestClient

from app.services import processing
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
    def boom(_db, _meeting) -> None:
        raise RuntimeError("модель не ответила")

    monkeypatch.setattr(processing, "_fill_demo_content", boom)
    m = create(client, auth_headers)
    upload(client, auth_headers, m["id"])

    st = client.get(f"/v1/meetings/{m['id']}/status", headers=auth_headers).json()
    assert st["status"] == "failed"
    assert "модель не ответила" in st["error"]
    full = client.get(f"/v1/meetings/{m['id']}", headers=auth_headers).json()
    assert full["summary"] is None


def test_process_skips_meeting_without_audio(client: TestClient, auth_headers: dict) -> None:
    m = create(client, auth_headers)
    processing.process_meeting(m["id"])  # статус uploading — ничего не делаем
    st = client.get(f"/v1/meetings/{m['id']}/status", headers=auth_headers).json()
    assert st["status"] == "uploading"
