"""Проверка моделей расшифровки на своей записи — запускается один раз, когда появился ключ.

    uv run python -m app.services.ai.check путь/к/записи.m4a

Берёт первую минуту записи (лучше, чтобы там говорили хотя бы двое), отправляет её в несколько
моделей OpenRouter с разметкой спикеров и печатает: сработало ли, сколько спикеров найдено,
начало расшифровки и цену запроса. Лучшую модель вписать в `.env`: `OPENROUTER_STT_MODEL=...`.
"""

import argparse
import json
import sys
import tempfile
from pathlib import Path

from app.core.config import get_settings
from app.services.ai.audio import split_audio
from app.services.ai.openrouter import OpenRouterClient
from app.services.ai.pipeline import segments_from_response
from app.services.ai.types import AiError

# Проверено 27.11.2026 на русском диалоге (73 с): разметку спикеров флагом `diarize` принимают
# ElevenLabs (спикеры у слов, разделение верное — выбрана по умолчанию) и Deepgram (флаг принят,
# но всё приписано одному спикеру). AssemblyAI, Grok STT и Voxtral отвечают 400 «does not support diarize».
CANDIDATES = [
    ("elevenlabs/scribe-v2", {"diarize": True}),
    ("assemblyai/universal-3-6-pro", {"diarize": True}),
    ("deepgram/nova-3", {"diarize": True}),
    ("x-ai/grok-stt-2.0", {"diarize": True}),
    ("mistralai/voxtral-small-transcribe-3-0", {"diarize": True}),
    ("microsoft/mai-transcribe-2", {"provider": {"options": {"azure": {"diarization": {"enabled": True}}}}}),
]


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("audio", type=Path)
    parser.add_argument("--seconds", type=int, default=60, help="сколько секунд записи отправлять")
    parser.add_argument("--model", action="append", help="проверить только эти модели")
    args = parser.parse_args()

    settings = get_settings()
    try:
        client = OpenRouterClient(
            settings.openrouter_api_key, base_url=settings.openrouter_base_url, retries=0
        )
    except AiError as e:
        print(f"Ошибка: {e}. Впиши OPENROUTER_API_KEY в backend/.env")
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        chunk = split_audio(args.audio, Path(tmp), args.seconds)[0]
        print(f"Отправляю {chunk.duration_sec:.0f} с записи, язык {settings.ai_language}\n")
        for model, extra in CANDIDATES:
            if args.model and model not in args.model:
                continue
            try:
                resp = client.transcribe(chunk.path, model=model, language=settings.ai_language, extra=extra)
            except AiError as e:
                print(f"✗ {model}: {e}\n")
                continue
            segs = segments_from_response(resp, chunk_index=0, offset_sec=0)
            speakers = sorted({s.label for s in segs})
            cost = (resp.get("usage") or {}).get("cost")
            print(f"✓ {model}: спикеров {len(speakers)}, реплик {len(segs)}, цена ${cost}")
            for s in segs[:4]:
                print(f"    [{s.label}] {s.text[:90]}")
            print()

        try:
            answer = client.chat_json(
                model=settings.openrouter_llm_model,
                system='Ответь JSON-объектом {"ok": true}.',
                user="Проверка связи.",
            )
            print(
                f"✓ модель итогов {settings.openrouter_llm_model}: {json.dumps(answer, ensure_ascii=False)}"
            )
        except AiError as e:
            print(f"✗ модель итогов {settings.openrouter_llm_model}: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
