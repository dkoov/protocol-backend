from fastapi import APIRouter, status
from sqlalchemy import func, select

from app.api.deps import CurrentUser, DbSession
from app.core.config import get_settings
from app.core.errors import ApiError
from app.models import User
from app.models.user import current_period
from app.schemas.user import (
    ChangeEmailRequest,
    ChangeEmailResponse,
    ConfirmEmailChangeRequest,
    UpdateMeRequest,
    UserOut,
)
from app.services import auth as auth_service
from app.services import codes
from app.services.storage import delete_user_files

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me", response_model=UserOut)
def get_me(user: CurrentUser, db: DbSession) -> UserOut:
    if user.minutes_period != current_period():
        user.roll_minutes_period()
        db.commit()
    return user


@router.patch("/me", response_model=UserOut)
def update_me(body: UpdateMeRequest, user: CurrentUser, db: DbSession) -> UserOut:
    """Сменить имя в профиле."""
    user.name = body.name.strip()
    db.commit()
    db.refresh(user)
    return user


@router.post("/me/email", response_model=ChangeEmailResponse)
def change_email(body: ChangeEmailRequest, user: CurrentUser, db: DbSession) -> ChangeEmailResponse:
    """Сменить почту. Если сервер подтверждает почту — код уходит на новый адрес, смена после его ввода."""
    email = body.email.strip().lower()
    if email == (user.email or ""):
        return ChangeEmailResponse(user=user, verification_required=False)
    taken = db.scalar(select(User.id).where(func.lower(User.email) == email, User.id != user.id))
    if taken is not None:
        raise ApiError(status.HTTP_409_CONFLICT, "email_taken", "Эта почта уже привязана к другому аккаунту")
    if not get_settings().email_verification:
        user.email = email
        user.email_verified = True
        user.pending_email = None
        db.commit()
        db.refresh(user)
        return ChangeEmailResponse(user=user, verification_required=False)
    user.pending_email = email
    code = codes.issue_email_code(db, user.id, "change_email")
    db.commit()
    # Ошибки отправки — понятными 422/503, как при регистрации.
    auth_service._send(email, code, "change_email")
    return ChangeEmailResponse(user=user, verification_required=True)


@router.post("/me/email/confirm", response_model=UserOut)
def confirm_email_change(body: ConfirmEmailChangeRequest, user: CurrentUser, db: DbSession) -> UserOut:
    """Код из письма на новую почту → почта сменилась."""
    if not user.pending_email:
        raise ApiError(status.HTTP_400_BAD_REQUEST, "no_pending_email", "Сначала укажите новую почту")
    codes.check_email_code(db, user.id, "change_email", body.code)
    taken = db.scalar(select(User.id).where(func.lower(User.email) == user.pending_email, User.id != user.id))
    if taken is not None:
        raise ApiError(status.HTTP_409_CONFLICT, "email_taken", "Эта почта уже привязана к другому аккаунту")
    user.email = user.pending_email
    user.email_verified = True
    user.pending_email = None
    db.commit()
    db.refresh(user)
    return user


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_me(user: CurrentUser, db: DbSession) -> None:
    """Удаляет пользователя со всеми встречами, аудио и задачами (152-ФЗ)."""
    delete_user_files(user.id)
    db.delete(user)
    db.commit()
