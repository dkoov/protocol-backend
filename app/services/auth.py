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
from app.services import codes, mailer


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


def register(
    db: Session, *, name: str, email: str, password: str, consent_given: bool, terms_accepted: bool
) -> User:
    """Создаёт пользователя. При подтверждении почты он не войдёт, пока не введёт код из письма."""
    missing = []
    if not consent_given:
        missing.append(
            {"field": "consentGiven", "message": "Нужно согласие на обработку персональных данных"}
        )
    if not terms_accepted:
        missing.append({"field": "termsAccepted", "message": "Нужно принять пользовательское соглашение"})
    if missing:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "validation_error", "Некорректные данные", missing
        )
    settings = get_settings()
    email = email.lower()
    user = db.scalar(select(User).where(User.email == email))
    if user is not None and user.email_verified:
        raise ApiError(status.HTTP_409_CONFLICT, "email_taken", "Пользователь с таким email уже существует")
    is_new = user is None
    if user is None:
        user = User(email=email, minutes_limit=settings.default_minutes_limit)
        db.add(user)
    # Неподтверждённую регистрацию можно повторить: например, если ошиблись в пароле или не дошло письмо.
    user.name = name
    user.password_hash = hash_password(password)
    user.email_verified = not settings.email_verification
    user.consented_at = utcnow()  # когда дано согласие: оператор должен уметь это показать
    db.commit()
    db.refresh(user)
    if not user.email_verified:
        try:
            send_verification_code(db, user, ignore_cooldown=True)
        except ApiError:
            if is_new:  # письмо не ушло — не оставляем висеть регистрацию, которую нельзя подтвердить
                db.delete(user)
                db.commit()
            raise
    return user


def send_verification_code(db: Session, user: User, *, ignore_cooldown: bool = False) -> None:
    try:
        code = codes.issue_email_code(db, user.id, "verify_email")
    except ApiError:
        if ignore_cooldown:
            return  # код уже отправлен меньше минуты назад — новый не шлём, старый действует
        raise
    _send(user.email, code, "verify_email")


def _send(email: str, code: str, purpose: str) -> None:
    """Отправка письма с понятными ошибками вместо 500."""
    try:
        mailer.send_code(email, code, purpose)
    except mailer.MailError as e:
        if e.bad_address:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "email_undeliverable",
                "Не получилось отправить письмо на этот адрес. Проверьте почту",
            ) from e
        raise ApiError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "mail_unavailable",
            "Не удалось отправить письмо, попробуйте позже",
        ) from e


def login(db: Session, *, email: str, password: str) -> User:
    user = db.scalar(select(User).where(User.email == email.lower()))
    if user is None or not user.password_hash or not verify_password(password, user.password_hash):
        raise ApiError(status.HTTP_401_UNAUTHORIZED, "invalid_credentials", "Неверный email или пароль")
    if not user.email_verified:
        send_verification_code(db, user, ignore_cooldown=True)
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "email_not_verified",
            "Подтвердите почту: мы отправили код на " + user.email,
        )
    return user


def verify_email(db: Session, *, email: str, code: str) -> User:
    user = db.scalar(select(User).where(User.email == email.lower()))
    if user is None:
        raise ApiError(status.HTTP_400_BAD_REQUEST, "invalid_code", "Неверный код")
    if not user.email_verified:
        codes.check_email_code(db, user.id, "verify_email", code)
        user.email_verified = True
        db.commit()
    return user


def resend_verification(db: Session, *, email: str) -> None:
    user = db.scalar(select(User).where(User.email == email.lower()))
    if user is not None and not user.email_verified:
        send_verification_code(db, user)


def forgot_password(db: Session, *, email: str) -> None:
    """Код на почту. Отвечаем одинаково, есть такой адрес или нет, — чтобы нельзя было перебирать почты."""
    user = db.scalar(select(User).where(User.email == email.lower()))
    if user is None:
        return
    code = codes.issue_email_code(db, user.id, "reset_password")
    _send(user.email, code, "reset_password")


def reset_password(db: Session, *, email: str, code: str, new_password: str) -> User:
    user = db.scalar(select(User).where(User.email == email.lower()))
    if user is None:
        raise ApiError(status.HTTP_400_BAD_REQUEST, "invalid_code", "Неверный код")
    codes.check_email_code(db, user.id, "reset_password", code)
    user.password_hash = hash_password(new_password)
    user.email_verified = True  # код пришёл на эту почту — значит, она настоящая
    # Сброс пароля выкидывает все старые сессии.
    for token in db.scalars(select(RefreshToken).where(RefreshToken.user_id == user.id)):
        if token.revoked_at is None:
            token.revoked_at = utcnow()
    db.commit()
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
