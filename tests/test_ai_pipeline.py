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

    def __init__(self, unify_answer: dict | Exception | None = None):
        self.stt_calls: list[Path] = []
        self.chat_calls: list[str] = []
        self.unify_answer = unify_answer

    def transcribe(self, path: Path, *, model: str, language: str | None, extra: dict | None) -> dict:
        assert path.suffix == ".mp3" and path.stat().st_size > 0
        assert language == "ru"
        i = len(self.stt_calls)
        self.stt_calls.append(path)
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
    m = create(client, auth_headers, duration=6)  # 2026-11-17, вторник
    upload_wav(client, auth_headers, m["id"], make_wav(tmp_path / "a.wav", 6))

    assert len(fake.stt_calls) == 2  # 6 секунд кусками по 3
    full = client.get(f"/v1/meetings/{m['id']}", headers=auth_headers).json()
    assert full["status"] == "ready", full["error"]
    assert [s["name"] for s in full["speakers"]] == ["Анна", "Олег"]
    assert full["summary"]["decisions"] == ["КП готовит Олег"]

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
    m = create(client, auth_headers, duration=6)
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
    m = create(client, auth_headers, duration=2)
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


def test_segments_take_speaker_from_words_when_missing() -> None:
    resp = {
        "segments": [{"start": 0, "end": 2, "text": " Привет "}],
        "words": [{"word": "Привет", "start": 0.1, "end": 0.5, "speaker": 3}],
    }
    segs = segments_from_response(resp, chunk_index=2, offset_sec=10)
    assert (segs[0].label, segs[0].start_ms, segs[0].text) == ("2:3", 10_000, "Привет")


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
