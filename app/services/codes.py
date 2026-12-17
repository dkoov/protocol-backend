"""Одноразовые коды: 6 цифр в письме или длинный токен для возврата из VK/Яндекса."""

import hashlib
import secrets
import uuid
from datetime import timedelta

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ApiError
from app.models import AuthCode
from app.models.common import utcnow

EMAIL_CODE_TTL = timedelta(minutes=15)
OAUTH_CODE_TTL = timedelta(minutes=3)
RESEND_COOLDOWN = timedelta(seconds=60)
MAX_ATTEMPTS = 5


def _hash(code: str) -> str:
    return hashlib.sha256((get_settings().jwt_secret + ":" + code).encode()).hexdigest()


def issue_email_code(db: Session, user_id: uuid.UUID, purpose: str) -> str:
    """Новый 6-значный код; старые коды той же цели гасятся. Не чаще раза в минуту."""
    now = utcnow()
    active = list(
        db.scalars(
            select(AuthCode).where(
                AuthCode.user_id == user_id, AuthCode.purpose == purpose, AuthCode.used_at.is_(None)
            )
        )
    )
    latest = max((c.created_at for c in active), default=None)
    if latest is not None and now - latest < RESEND_COOLDOWN:
        wait = int((RESEND_COOLDOWN - (now - latest)).total_seconds()) + 1
        raise ApiError(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "too_many_requests",
            f"Новый код можно запросить через {wait} с",
        )
    for c in active:
        c.used_at = now
    code = f"{secrets.randbelow(1_000_000):06d}"
    db.add(AuthCode(user_id=user_id, purpose=purpose, code_hash=_hash(code), expires_at=now + EMAIL_CODE_TTL))
    db.commit()
    return code


def check_email_code(db: Session, user_id: uuid.UUID, purpose: str, code: str) -> None:
    """Проверяет код и гасит его. Ошибки — понятным текстом для пользователя."""
    now = utcnow()
    record = db.scalar(
        select(AuthCode)
        .where(AuthCode.user_id == user_id, AuthCode.purpose == purpose, AuthCode.used_at.is_(None))
        .order_by(AuthCode.created_at.desc())
    )
    if record is None or record.expires_at <= now:
        raise ApiError(status.HTTP_400_BAD_REQUEST, "code_expired", "Код устарел, запросите новый")
    if record.attempts >= MAX_ATTEMPTS:
        raise ApiError(
            status.HTTP_400_BAD_REQUEST, "code_expired", "Слишком много попыток, запросите новый код"
        )
    if not secrets.compare_digest(record.code_hash, _hash(code.strip())):
        record.attempts += 1
        db.commit()
        raise ApiError(status.HTTP_400_BAD_REQUEST, "invalid_code", "Неверный код")
    record.used_at = now
    db.commit()


def issue_oauth_code(db: Session, user_id: uuid.UUID) -> str:
    code = secrets.token_urlsafe(32)
    db.add(
        AuthCode(
            user_id=user_id, purpose="oauth", code_hash=_hash(code), expires_at=utcnow() + OAUTH_CODE_TTL
        )
    )
    db.commit()
    return code


def take_oauth_code(db: Session, code: str) -> uuid.UUID:
    record = db.scalar(select(AuthCode).where(AuthCode.purpose == "oauth", AuthCode.code_hash == _hash(code)))
    if record is None or record.used_at is not None or record.expires_at <= utcnow():
        raise ApiError(status.HTTP_401_UNAUTHORIZED, "invalid_code", "Вход не удался, попробуйте ещё раз")
    record.used_at = utcnow()
    db.commit()
    return record.user_id
