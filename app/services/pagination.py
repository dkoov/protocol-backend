"""Курсорная пагинация: курсор — base64 от `"<iso-datetime>|<id>"` последнего элемента страницы."""

import base64
import binascii
import uuid
from datetime import datetime

from fastapi import status

from app.core.errors import ApiError


def encode_cursor(ts: datetime, item_id: uuid.UUID) -> str:
    raw = f"{ts.isoformat()}|{item_id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        ts_raw, id_raw = base64.urlsafe_b64decode(padded).decode().split("|", 1)
        return datetime.fromisoformat(ts_raw), uuid.UUID(id_raw)
    except (binascii.Error, ValueError, UnicodeDecodeError) as e:
        raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_cursor", "Некорректный курсор") from e
