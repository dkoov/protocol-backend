"""Хранилище аудиофайлов на диске: `STORAGE_DIR/<user_id>/<meeting_id>.<ext>`."""

import shutil
import uuid
from pathlib import Path
from typing import BinaryIO

from app.core.config import get_settings

CONTENT_TYPE_EXT = {
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/m4a": "m4a",
    "audio/aac": "aac",
    "audio/x-aac": "aac",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/ogg": "ogg",
    "audio/opus": "ogg",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/flac": "flac",
    "audio/x-flac": "flac",
    "audio/webm": "webm",
    "video/mp4": "m4a",  # записи Zoom/Telegram иногда приходят как mp4 со звуком
}

# Когда клиент не знает тип (application/octet-stream), формат берём по расширению.
EXT_CONTENT_TYPE = {
    "m4a": "audio/mp4",
    "mp4": "audio/mp4",
    "aac": "audio/aac",
    "mp3": "audio/mpeg",
    "ogg": "audio/ogg",
    "oga": "audio/ogg",
    "opus": "audio/ogg",
    "wav": "audio/wav",
    "flac": "audio/flac",
    "webm": "audio/webm",
}

SUPPORTED_FORMATS_TEXT = "Поддерживаются m4a, mp3, ogg, wav, flac, aac и webm"


def media_type_for(content_type: str | None, filename: str | None) -> str | None:
    """Тип аудио по заголовку, а если он общий или пустой — по расширению файла."""
    media_type = (content_type or "").split(";")[0].strip().lower()
    if media_type in CONTENT_TYPE_EXT:
        return media_type
    ext = (filename or "").rsplit(".", 1)[-1].lower() if "." in (filename or "") else ""
    return EXT_CONTENT_TYPE.get(ext)


_CHUNK = 1024 * 1024


class FileTooLarge(Exception):
    pass


def _user_dir(user_id: uuid.UUID) -> Path:
    return get_settings().storage_dir / str(user_id)


def save_audio(
    user_id: uuid.UUID, meeting_id: uuid.UUID, content_type: str, stream: BinaryIO, *, max_bytes: int
) -> Path:
    """Копирует поток в файл, следя за размером. При превышении файл удаляется."""
    ext = CONTENT_TYPE_EXT[content_type]
    directory = _user_dir(user_id)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{meeting_id}.{ext}"
    written = 0
    with path.open("wb") as out:
        while chunk := stream.read(_CHUNK):
            written += len(chunk)
            if written > max_bytes:
                out.close()
                path.unlink(missing_ok=True)
                raise FileTooLarge
            out.write(chunk)
    return path


def delete_file(path: str | None) -> None:
    if path:
        Path(path).unlink(missing_ok=True)


def delete_user_files(user_id: uuid.UUID) -> None:
    shutil.rmtree(_user_dir(user_id), ignore_errors=True)
