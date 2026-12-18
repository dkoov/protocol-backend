import uuid
from datetime import datetime

from pydantic import EmailStr, Field

from app.schemas.common import ApiModel


class UserOut(ApiModel):
    id: uuid.UUID
    name: str
    email: str | None
    minutes_used: int
    minutes_limit: int
    # Купленные минуты: не сгорают, тратятся после бесплатных.
    bonus_minutes: int = 0
    created_at: datetime


class UpdateMeRequest(ApiModel):
    name: str = Field(min_length=1, max_length=100)


class ChangeEmailRequest(ApiModel):
    email: EmailStr


class ConfirmEmailChangeRequest(ApiModel):
    code: str = Field(min_length=4, max_length=10)


class ChangeEmailResponse(ApiModel):
    """Если сервер проверяет почту, на новый адрес ушёл код, а почта сменится после его ввода."""

    user: UserOut
    verification_required: bool
