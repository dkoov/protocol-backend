import uuid
from datetime import datetime

from app.schemas.common import ApiModel


class UserOut(ApiModel):
    id: uuid.UUID
    name: str
    email: str
    minutes_used: int
    minutes_limit: int
    created_at: datetime
