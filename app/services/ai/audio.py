"""Подготовка аудио для облачной расшифровки.

У OpenRouter два ограничения: файл до 25 МБ и около 60 секунд на обработку одного запроса.
Поэтому запись переводится в лёгкий mp3 (моно, 16 кГц — этого хватает для речи)
и режется на куски по `chunk_sec` секунд. Смещение каждого куска нужно, чтобы потом
склеить реплики в общую шкалу времени встречи.
"""

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.services.ai.types import AiError


@dataclass
class AudioChunk:
    path: Path
    offset_sec: float
    duration_sec: float


def _require(tool: str) -> str:
    path = shutil.which(tool)
    if path is None:
        raise AiError(f"На сервере не установлен {tool}")
    return path


def probe_duration(path: Path) -> float:
    out = subprocess.run(
        [_require("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        return float(json.loads(out.stdout)["format"]["duration"])
    except (KeyError, ValueError, json.JSONDecodeError) as e:
        raise AiError("Не удалось прочитать аудиофайл") from e


def split_audio(src: Path, workdir: Path, chunk_sec: int) -> list[AudioChunk]:
    """Режет запись на mp3-куски. Возвращает их по порядку с реальными смещениями."""
    workdir.mkdir(parents=True, exist_ok=True)
    pattern = workdir / "chunk_%03d.mp3"
    result = subprocess.run(
        [
            _require("ffmpeg"),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(src),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-b:a",
            "48k",
            "-f",
            "segment",
            "-segment_time",
            str(chunk_sec),
            "-reset_timestamps",
            "1",
            str(pattern),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise AiError("Не удалось обработать аудиофайл")

    chunks: list[AudioChunk] = []
    offset = 0.0
    for path in sorted(workdir.glob("chunk_*.mp3")):
        duration = probe_duration(path)
        if duration < 0.3:  # хвост из пары кадров не несёт речи
            continue
        chunks.append(AudioChunk(path=path, offset_sec=offset, duration_sec=duration))
        offset += duration
    if not chunks:
        raise AiError("Запись пустая")
    return chunks
