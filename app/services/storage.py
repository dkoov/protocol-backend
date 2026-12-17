"""Хранилище аудиофайлов на диске: `STORAGE_DIR/<user_id>/<meeting_id>.<ext>`."""

import shutil
import uuid
from pathlib import Path
from typing import BinaryIO

from app.core.config import get_settings

CONTENT_TYPE_EXT = {
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/aac": "m4a",
    "audio/ogg": "ogg",
    "audio/opus": "ogg",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
}


def _user_dir(user_id: uuid.UUID) -> Path:
    return get_settings().storage_dir / str(user_id)


def save_audio(user_id: uuid.UUID, meeting_id: uuid.UUID, content_type: str, stream: BinaryIO) -> Path:
    ext = CONTENT_TYPE_EXT[content_type]
    directory = _user_dir(user_id)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{meeting_id}.{ext}"
    with path.open("wb") as out:
        shutil.copyfileobj(stream, out)
    return path


def delete_file(path: str | None) -> None:
    if path:
        Path(path).unlink(missing_ok=True)


def delete_user_files(user_id: uuid.UUID) -> None:
    shutil.rmtree(_user_dir(user_id), ignore_errors=True)
