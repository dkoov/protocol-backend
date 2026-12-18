"""Настоящий пайплайн без настоящей нейросети: OpenRouter подменён, ffmpeg — настоящий."""

import io
import json
import shutil
import subprocess
from datetime import date
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.services import processing
from app.services.ai.openrouter import OpenRouterClient, parse_json_object
from app.services.ai.pipeline import merge_adjacent, segments_from_response
from app.services.ai.types import AiError, ResultSegment
from tests.test_meetings import create

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="нужен ffmpeg")


def make_wav(path: Path, seconds: int) -> bytes:
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}",
            "-ac",
            "1",
            "-ar",
            "16000",
            str(path),
        ],
        check=True,
    )
    return path.read_bytes()


class ScriptedClient:
    """Отвечает как OpenRouter: два куска расшифровки, потом сведение спикеров, потом итоги."""

    def __init__(self, unify_answer: dict | Exception | None = None, reject_keyterms: bool = False):
        self.stt_calls: list[Path] = []
        self.stt_keyterms: list[list[str] | None] = []
        self.chat_calls: list[str] = []
        self.unify_answer = unify_answer
        self.reject_keyterms = reject_keyterms

    def transcribe(
        self,
        path: Path,
        *,
        model: str,
        language: str | None,
        extra: dict | None,
        keyterms: list[str] | None = None,
    ) -> dict:
        assert path.suffix == ".mp3" and path.stat().st_size > 0
        assert language == "ru"
        if keyterms and self.reject_keyterms:
            raise AiError("Нейросеть недоступна (400 keyterms not supported)", status_code=400)
        i = len(self.stt_calls)
        self.stt_calls.append(path)
        self.stt_keyterms.append(keyterms)
        if i == 0:
            return {
                "segments": [
                    {
                        "start": 0.0,
                        "end": 2.0,
                        "text": "Олег, сможешь подготовить КП до пятницы?",
                        "speaker": 0,
                    },
                    {"start": 2.5, "end": 4.0, "text": "Да, сделаю.", "speaker": 1},
                ]
            }
        return {
            "segments": [
                # Во втором куске номера спикеров перепутаны: 0 — это Олег.
                {"start": 0.5, "end": 2.0, "text": "И ещё созвонюсь с подрядчиком.", "speaker": 0},
                {"start": 2.2, "end": 3.0, "text": "Отлично, договорились.", "speaker": 1},
            ]
        }

    def chat_json(self, *, model: str, system: str, user: str, temperature: float = 0.2) -> dict:
        self.chat_calls.append(user)
        if "кусок:номер" in system:
            if isinstance(self.unify_answer, Exception):
                raise self.unify_answer
            return self.unify_answer or {
                "speakers": [
                    {"labels": ["0:0", "1:1"], "name": "Анна"},
                    {"labels": ["0:1", "1:0"], "name": "Олег"},
                ]
            }
        return {
            "overview": "Договорились о КП и звонке подрядчику.",
            "topics": [
                {"title": "КП", "summary": "Олег готовит КП к пятнице."},
                {"title": "", "summary": "x"},
            ],
            "decisions": ["КП готовит Олег"],
            "tasks": [
                {"title": "Подготовить КП", "assignee": "Олег", "due_date": "2026-11-20"},
                {"title": "Созвониться с подрядчиком", "assignee": "Олег", "due_date": "2020-01-01"},
                {"title": "", "assignee": None, "due_date": None},
            ],
        }


@pytest.fixture
def openrouter_mode(monkeypatch: pytest.MonkeyPatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ai_provider", "openrouter")
    monkeypatch.setattr(settings, "ai_chunk_sec", 3)
    holder = {}

    def factory(_settings):
        return holder["client"]

    monkeypatch.setattr(processing, "make_client", factory)
    return holder


def upload_wav(client: TestClient, headers: dict, meeting_id: str, data: bytes) -> None:
    r = client.post(
        f"/v1/meetings/{meeting_id}/audio",
        headers=headers,
        files={"file": ("rec.wav", io.BytesIO(data), "audio/wav")},
    )
    assert r.status_code == 202, r.text


@needs_ffmpeg
def test_real_pipeline_unifies_speakers_and_saves_protocol(
    client: TestClient, auth_headers: dict, openrouter_mode: dict, tmp_path: Path
) -> None:
    fake = ScriptedClient()
    openrouter_mode["client"] = fake
    m = create(client, auth_headers, duration=16)  # 2026-11-17, вторник
    upload_wav(client, auth_headers, m["id"], make_wav(tmp_path / "a.wav", 6))

    assert len(fake.stt_calls) == 2  # 6 секунд кусками по 3
    full = client.get(f"/v1/meetings/{m['id']}", headers=auth_headers).json()
    assert full["status"] == "ready", full["error"]
    assert [s["name"] for s in full["speakers"]] == ["Анна", "Олег"]
    assert full["summary"]["decisions"] == ["КП готовит Олег"]
    assert full["summary"]["topics"] == [{"title": "КП", "summary": "Олег готовит КП к пятнице."}]

    tr = client.get(f"/v1/meetings/{m['id']}/transcript", headers=auth_headers).json()["items"]
    who = [(s["speakerId"], s["text"][:12]) for s in tr]
    assert who == [
        ("spk_0", "Олег, сможеш"),
        ("spk_1", "Да, сделаю. "),  # реплика Олега из второго куска приклеилась к его же реплике
        ("spk_0", "Отлично, дог"),
    ]
    # Смещение второго куска учтено: реплика начинается после 3-й секунды.
    assert tr[2]["startMs"] >= 3000

    tasks = client.get(f"/v1/meetings/{m['id']}/tasks", headers=auth_headers).json()["items"]
    by_title = {t["title"]: t for t in tasks}
    assert set(by_title) == {"Подготовить КП", "Созвониться с подрядчиком"}
    assert by_title["Подготовить КП"]["dueDate"] == "2026-11-20"
    assert by_title["Созвониться с подрядчиком"]["dueDate"] is None  # дата в прошлом отброшена
    assert "Дата встречи: 2026-11-17 (вторник)" in fake.chat_calls[1]


@needs_ffmpeg
def test_unify_failure_keeps_chunk_speakers(
    client: TestClient, auth_headers: dict, openrouter_mode: dict, tmp_path: Path
) -> None:
    openrouter_mode["client"] = ScriptedClient(unify_answer=AiError("сбой"))
    m = create(client, auth_headers, duration=16)
    upload_wav(client, auth_headers, m["id"], make_wav(tmp_path / "a.wav", 6))
    full = client.get(f"/v1/meetings/{m['id']}", headers=auth_headers).json()
    assert full["status"] == "ready"
    assert [s["name"] for s in full["speakers"]] == ["Спикер 1", "Спикер 2", "Спикер 3", "Спикер 4"]


@needs_ffmpeg
def test_missing_api_key_fails_meeting_with_clear_message(
    client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "ai_provider", "openrouter")
    monkeypatch.setattr(settings, "openrouter_api_key", "")
    m = create(client, auth_headers, duration=16)
    upload_wav(client, auth_headers, m["id"], make_wav(tmp_path / "a.wav", 2))
    st = client.get(f"/v1/meetings/{m['id']}/status", headers=auth_headers).json()
    assert st["status"] == "failed"
    assert st["error"] == "Не настроен ключ нейросети на сервере"


# ---------------------------------------------------------------- клиент OpenRouter


def test_client_sends_documented_request_and_retries(tmp_path: Path) -> None:
    audio = tmp_path / "chunk.mp3"
    audio.write_bytes(b"ID3fake")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(503, json={"error": {"code": 503, "message": "busy"}})
        return httpx.Response(200, json={"text": "привет", "segments": []})

    client = OpenRouterClient("sk-test", http=httpx.Client(transport=httpx.MockTransport(handler)), retries=1)
    client._retries = 1
    import app.services.ai.openrouter as mod

    mod.time.sleep = lambda _s: None  # без пауз в тесте
    out = client.transcribe(
        audio, model="m", language="ru", extra={"provider": {"options": {"azure": {"x": 1}}}}
    )
    assert out["text"] == "привет"
    body = json.loads(seen[-1].content)
    assert seen[-1].url.path == "/api/v1/audio/transcriptions"
    assert seen[-1].headers["authorization"] == "Bearer sk-test"
    assert body["response_format"] == "verbose_json"
    assert body["input_audio"]["format"] == "mp3"
    assert body["language"] == "ru"
    assert body["provider"]["options"]["azure"] == {"x": 1}


def test_client_maps_payment_error_to_russian_message(tmp_path: Path) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(402, json={"error": {"code": 402, "message": "Insufficient credits"}})

    client = OpenRouterClient("sk-test", http=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(AiError, match="Закончились деньги"):
        client.chat_json(model="m", system="s", user="u")


def test_parse_json_object_tolerates_code_fences() -> None:
    assert parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_object('Вот ответ: {"a": 2} — готово') == {"a": 2}
    with pytest.raises(AiError):
        parse_json_object("не json")


def test_segments_built_from_word_speakers() -> None:
    """Как отвечает ElevenLabs: один сегмент на весь кусок, спикеры только у слов."""
    resp = {
        "segments": [{"start": 0, "end": 6, "text": "А манту? Отказались. Это же не прививка."}],
        "words": [
            {"word": "А", "start": 0.0, "end": 0.2, "speaker": 1},
            {"word": "манту?", "start": 0.2, "end": 0.8, "speaker": 1},
            {"word": "Отказались.", "start": 1.0, "end": 1.9, "speaker": 0},
            {"word": " ", "start": 1.9, "end": 2.0, "type": "spacing"},
            {"word": "Это", "start": 2.0, "end": 2.3, "speaker": 1},
            {"word": "же", "start": 2.3, "end": 2.5, "speaker": 1},
            {"word": "(смех)", "start": 2.5, "end": 3.0, "type": "audio_event"},
            {"word": "не", "start": 5.0, "end": 5.2, "speaker": 1},  # пауза 2.5 с — новая реплика
            {"word": "прививка.", "start": 5.2, "end": 6.0, "speaker": 1},
        ],
    }
    segs = segments_from_response(resp, chunk_index=1, offset_sec=10)
    assert [(s.label, s.text) for s in segs] == [
        ("1:1", "А манту?"),
        ("1:0", "Отказались."),
        ("1:1", "Это же"),
        ("1:1", "не прививка."),
    ]
    assert (segs[0].start_ms, segs[0].end_ms) == (10_000, 10_800)


def test_segments_fallback_without_word_speakers() -> None:
    resp = {
        "segments": [{"start": 0, "end": 2, "text": " Привет ", "speaker": 2}],
        "words": [{"word": "Привет"}],
    }
    segs = segments_from_response(resp, chunk_index=0, offset_sec=0)
    assert [(s.label, s.text) for s in segs] == [("0:2", "Привет")]


def test_merge_adjacent_joins_same_speaker() -> None:
    segs = [
        ResultSegment("spk_0", 0, 1000, "Раз."),
        ResultSegment("spk_0", 1500, 2000, "Два."),
        ResultSegment("spk_1", 2100, 3000, "Три."),
        ResultSegment("spk_0", 9000, 9500, "Четыре."),
    ]
    out = merge_adjacent(segs)
    assert [(s.speaker_id, s.text) for s in out] == [
        ("spk_0", "Раз. Два."),
        ("spk_1", "Три."),
        ("spk_0", "Четыре."),
    ]


def test_meeting_date_helper() -> None:
    from app.services.ai.pipeline import _parse_due

    d = date(2026, 11, 17)
    assert _parse_due("2026-11-20", d) == date(2026, 11, 20)
    assert _parse_due("2028-01-01", d) is None
    assert _parse_due("завтра", d) is None


# ---------------------------------------------------------------- документы


def make_docx(path: Path, paragraphs: list[str]) -> bytes:
    import docx

    d = docx.Document()
    for p in paragraphs:
        d.add_paragraph(p)
    d.save(path)
    return path.read_bytes()


def make_pdf(text: str) -> bytes:
    """Минимальный PDF с одной строкой латиницы — без внешних библиотек."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


def upload_doc(client: TestClient, headers: dict, meeting_id: str, name: str, data: bytes, ct: str):
    return client.post(
        f"/v1/meetings/{meeting_id}/documents", headers=headers, files={"file": (name, io.BytesIO(data), ct)}
    )


def test_documents_upload_list_delete(client: TestClient, auth_headers: dict, tmp_path: Path) -> None:
    m = create(client, auth_headers)
    docx_bytes = make_docx(
        tmp_path / "r.docx", ["Регламент закупок", "4.2. Скидка больше 10% согласуется с финансами."]
    )
    r = upload_doc(
        client,
        auth_headers,
        m["id"],
        "Регламент.docx",
        docx_bytes,
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert r.status_code == 201, r.text
    assert r.json()["filename"] == "Регламент.docx" and r.json()["charCount"] > 30

    r = upload_doc(
        client, auth_headers, m["id"], "spec.pdf", make_pdf("Alpha Logistic contract 2026"), "application/pdf"
    )
    assert r.status_code == 201, r.text

    r = upload_doc(
        client, auth_headers, m["id"], "notes.txt", "Заметки: «Вектор»".encode("cp1251"), "text/plain"
    )
    assert r.status_code == 201, r.text

    items = client.get(f"/v1/meetings/{m['id']}/documents", headers=auth_headers).json()["items"]
    assert [d["filename"] for d in items] == ["Регламент.docx", "spec.pdf", "notes.txt"]
    assert "text" not in items[0]  # текст наружу не отдаём

    assert (
        client.delete(f"/v1/meetings/{m['id']}/documents/{items[1]['id']}", headers=auth_headers).status_code
        == 204
    )
    assert len(client.get(f"/v1/meetings/{m['id']}/documents", headers=auth_headers).json()["items"]) == 2


def test_documents_reject_bad_files(client: TestClient, auth_headers: dict) -> None:
    m = create(client, auth_headers)
    r = upload_doc(client, auth_headers, m["id"], "img.png", b"\x89PNG", "image/png")
    assert r.status_code == 415 and r.json()["code"] == "unsupported_document"
    r = upload_doc(client, auth_headers, m["id"], "broken.pdf", b"%PDF-garbage", "application/pdf")
    assert r.status_code == 415
    r = upload_doc(client, auth_headers, m["id"], "empty.txt", b"   ", "text/plain")
    assert r.status_code == 415


def test_documents_are_private(client: TestClient, auth_headers: dict) -> None:
    from tests.conftest import register

    m = create(client, auth_headers)
    other = register(client, email="oleg@example.ru", name="Олег")
    h = {"Authorization": f"Bearer {other['tokens']['accessToken']}"}
    assert client.get(f"/v1/meetings/{m['id']}/documents", headers=h).status_code == 404
    assert upload_doc(client, h, m["id"], "a.txt", b"hello", "text/plain").status_code == 404


@needs_ffmpeg
def test_documents_reach_transcription_and_summary(
    client: TestClient, auth_headers: dict, openrouter_mode: dict, tmp_path: Path
) -> None:
    fake = ScriptedClient()
    openrouter_mode["client"] = fake
    m = create(client, auth_headers, duration=16)
    text = "Договор с ООО «Альфа-Логистик». Ответственный — Олег Петров. Пункт 4.2: скидка до 10%."
    assert (
        upload_doc(client, auth_headers, m["id"], "Договор.txt", text.encode(), "text/plain").status_code
        == 201
    )
    upload_wav(client, auth_headers, m["id"], make_wav(tmp_path / "a.wav", 6))

    assert fake.stt_keyterms[0] and "Альфа-Логистик" in fake.stt_keyterms[0]
    assert "Олег Петров" in fake.stt_keyterms[0]
    summary_prompt = fake.chat_calls[-1]
    assert "Документ «Договор.txt»" in summary_prompt and "Пункт 4.2" in summary_prompt


@needs_ffmpeg
def test_keyterms_rejected_by_model_falls_back(
    client: TestClient, auth_headers: dict, openrouter_mode: dict, tmp_path: Path
) -> None:
    fake = ScriptedClient(reject_keyterms=True)
    openrouter_mode["client"] = fake
    m = create(client, auth_headers, duration=16)
    upload_doc(client, auth_headers, m["id"], "d.txt", "Компания «Вектор»".encode(), "text/plain")
    upload_wav(client, auth_headers, m["id"], make_wav(tmp_path / "a.wav", 6))
    assert client.get(f"/v1/meetings/{m['id']}/status", headers=auth_headers).json()["status"] == "ready"
    assert fake.stt_keyterms == [None, None]


def test_resummarize_uses_new_documents_and_keeps_manual_tasks(
    client: TestClient, auth_headers: dict
) -> None:
    from tests.test_processing import upload

    m = create(client, auth_headers)
    upload(client, auth_headers, m["id"])  # демо-обработка
    manual = client.post(
        f"/v1/meetings/{m['id']}/tasks", headers=auth_headers, json={"title": "Моя задача"}
    ).json()
    before = client.get(f"/v1/meetings/{m['id']}", headers=auth_headers).json()["summary"]
    assert len(before["topics"]) == 3

    upload_doc(client, auth_headers, m["id"], "Регламент.txt", "Пункт 1".encode(), "text/plain")
    r = client.post(f"/v1/meetings/{m['id']}/resummarize", headers=auth_headers)
    assert r.status_code == 202

    full = client.get(f"/v1/meetings/{m['id']}", headers=auth_headers).json()
    assert full["status"] == "ready"
    assert any("«Регламент.txt»" in d for d in full["summary"]["decisions"])
    tasks = client.get(f"/v1/meetings/{m['id']}/tasks", headers=auth_headers).json()["items"]
    assert manual["id"] in {t["id"] for t in tasks}
    assert len([t for t in tasks if t["source"] == "extracted"]) == 3  # заменены, а не задвоены
    assert len(full["speakers"]) == 3  # расшифровка не тронута


def test_resummarize_requires_ready_meeting(client: TestClient, auth_headers: dict) -> None:
    m = create(client, auth_headers)
    r = client.post(f"/v1/meetings/{m['id']}/resummarize", headers=auth_headers)
    assert r.status_code == 409 and r.json()["code"] == "not_ready"


def test_resummarize_failure_keeps_old_summary(
    client: TestClient, auth_headers: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_processing import upload

    m = create(client, auth_headers)
    upload(client, auth_headers, m["id"])

    def boom(*_a, **_k):
        raise AiError("Закончились деньги на счёте нейросети")

    monkeypatch.setattr(processing, "_fake_summary", boom)
    client.post(f"/v1/meetings/{m['id']}/resummarize", headers=auth_headers)
    full = client.get(f"/v1/meetings/{m['id']}", headers=auth_headers).json()
    assert full["status"] == "ready"
    assert full["summary"] is not None
    assert full["error"] == "Не удалось обновить итоги: Закончились деньги на счёте нейросети"


def test_key_terms_heuristic() -> None:
    from app.services.documents import key_terms

    text = (
        "Встреча с ООО «Альфа-Логистик». Договор подписал Иван Сидоров. Потом Иван Сидоров уехал. Это важно."
    )
    terms = key_terms([text])
    assert "Альфа-Логистик" in terms and "Иван Сидоров" in terms
    assert "Встреча" not in terms and "Это" not in terms and "ООО" not in terms
