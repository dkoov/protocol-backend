import io
from urllib.parse import unquote

from docx import Document
from fastapi.testclient import TestClient
from pypdf import PdfReader

from tests.test_meetings import create
from tests.test_transcript_tasks import ready_meeting


def test_export_docx(client: TestClient, auth_headers: dict) -> None:
    m = ready_meeting(client, auth_headers, title="Планёрка: релиз/запуск")
    r = client.get(f"/v1/meetings/{m['id']}/export", headers=auth_headers, params={"format": "docx"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats")
    disposition = r.headers["content-disposition"]
    assert unquote(disposition.split("UTF-8''")[1]) == "Планёрка  релиз запуск.docx"

    text = "\n".join(p.text for p in Document(io.BytesIO(r.content)).paragraphs)
    assert "Планёрка: релиз/запуск" in text
    assert "Кратко" in text and "Решения" in text and "Задачи" in text
    assert "Расшифровка" in text
    assert m["summary"]["overview"] in text


def test_export_pdf_without_transcript(client: TestClient, auth_headers: dict) -> None:
    m = ready_meeting(client, auth_headers)
    r = client.get(
        f"/v1/meetings/{m['id']}/export",
        headers=auth_headers,
        params={"format": "pdf", "transcript": "false", "tz": "Asia/Yekaterinburg"},
    )
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(r.content)).pages)
    assert "Планёрка" in text  # кириллица на месте — шрифт подключился
    assert "Решения" in text
    assert "Расшифровка" not in text


def test_export_not_ready_and_foreign(client: TestClient, auth_headers: dict) -> None:
    m = create(client, auth_headers)
    r = client.get(f"/v1/meetings/{m['id']}/export", headers=auth_headers)
    assert r.status_code == 409
    assert r.json()["code"] == "not_ready"

    r = client.get(f"/v1/meetings/{m['id']}/export", headers=auth_headers, params={"format": "odt"})
    assert r.status_code == 422

    from tests.conftest import register

    other = register(client, email="oleg@example.ru", name="Олег")
    foreign = {"Authorization": f"Bearer {other['tokens']['accessToken']}"}
    r = client.get(f"/v1/meetings/{m['id']}/export", headers=foreign)
    assert r.status_code == 404


def test_meeting_language_saved(client: TestClient, auth_headers: dict) -> None:
    from app.core.db import SessionLocal
    from app.models import Meeting

    for lang, stored in [("en", "en"), ("auto", ""), (None, None)]:
        body = {"title": "Call", "startedAt": "2026-11-27T10:00:00Z", "durationSec": 60}
        if lang:
            body["language"] = lang
        r = client.post("/v1/meetings", headers=auth_headers, json=body)
        assert r.status_code == 201
        with SessionLocal() as db:
            assert db.get(Meeting, __import__("uuid").UUID(r.json()["id"])).language == stored

    r = client.post(
        "/v1/meetings",
        headers=auth_headers,
        json={"title": "Call", "startedAt": "2026-11-27T10:00:00Z", "durationSec": 60, "language": "de"},
    )
    assert r.status_code == 422
