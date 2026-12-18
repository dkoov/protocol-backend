import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field

from app.schemas.common import ApiModel


class UserOut(ApiModel):
    id: uuid.UUID
    name: str
    email: str | None
    minutes_used: int
    # Лимит этого месяца с учётом тарифа (у «Про» больше).
    minutes_limit: int = Field(validation_alias="monthly_minutes_limit")
    bonus_minutes: int = 0
    plan: Literal["free", "pro"] = "free"
    pro_until: datetime | None = None
    created_at: datetime
