import uuid
from datetime import datetime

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
