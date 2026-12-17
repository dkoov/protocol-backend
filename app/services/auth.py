from datetime import timedelta

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ApiError, unauthorized
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.models import RefreshToken, User
from app.models.common import utcnow
from app.schemas.auth import TokenPair


def issue_tokens(db: Session, user: User) -> TokenPair:
    settings = get_settings()
    raw_refresh = generate_refresh_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_refresh_token(raw_refresh),
            expires_at=utcnow() + timedelta(days=settings.refresh_token_ttl_days),
        )
    )
    db.commit()
    return TokenPair(
        access_token=create_access_token(user.id),
        refresh_token=raw_refresh,
        expires_in_sec=settings.access_token_ttl_sec,
    )


def register(db: Session, *, name: str, email: str, password: str, consent_given: bool) -> User:
    if not consent_given:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "validation_error",
            "Некорректные данные",
            [{"field": "consentGiven", "message": "Нужно согласие на обработку персональных данных"}],
        )
    email = email.lower()
    if db.scalar(select(User).where(User.email == email)):
        raise ApiError(status.HTTP_409_CONFLICT, "email_taken", "Пользователь с таким email уже существует")
    user = User(
        name=name,
        email=email,
        password_hash=hash_password(password),
        minutes_limit=get_settings().default_minutes_limit,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def login(db: Session, *, email: str, password: str) -> User:
    user = db.scalar(select(User).where(User.email == email.lower()))
    if user is None or not verify_password(password, user.password_hash):
        raise ApiError(status.HTTP_401_UNAUTHORIZED, "invalid_credentials", "Неверный email или пароль")
    return user


def _find_active_refresh(db: Session, raw_token: str) -> RefreshToken:
    token = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(raw_token)))
    if token is None or token.revoked_at is not None or token.expires_at <= utcnow():
        raise unauthorized("Refresh-токен недействителен")
    return token


def refresh(db: Session, raw_token: str) -> TokenPair:
    token = _find_active_refresh(db, raw_token)
    token.revoked_at = utcnow()
    user = db.get(User, token.user_id)
    if user is None:
        raise unauthorized()
    return issue_tokens(db, user)


def logout(db: Session, raw_token: str) -> None:
    token = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(raw_token)))
    if token is not None and token.revoked_at is None:
        token.revoked_at = utcnow()
        db.commit()
