import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field

from app.models import MeetingStatus
from app.schemas.common import ApiModel


class SpeakerOut(ApiModel):
    id: str
    name: str
    color_index: int


class SummaryTopicOut(ApiModel):
    title: str
    summary: str


class SummaryOut(ApiModel):
    overview: str
    decisions: list[str]
    topics: list[SummaryTopicOut] = []


class MeetingDocumentOut(ApiModel):
    id: uuid.UUID
    filename: str
    char_count: int
    created_at: datetime


class MeetingDocumentList(ApiModel):
    items: list[MeetingDocumentOut]


class MeetingCard(ApiModel):
    id: uuid.UUID
    title: str
    started_at: datetime
    duration_sec: int
    status: MeetingStatus
    created_at: datetime


class MeetingOut(MeetingCard):
    speakers: list[SpeakerOut]
    summary: SummaryOut | None
    marks: list[int]
    error: str | None
    # Обработка не удалась и минуты за встречу вернули на счёт.
    minutes_refunded: bool = False


class MeetingPage(ApiModel):
    items: list[MeetingCard]
    next_cursor: str | None


class CreateMeetingRequest(ApiModel):
    title: str = Field(min_length=1, max_length=200)
    started_at: datetime
    duration_sec: int = Field(ge=1)
    marks: list[int] = Field(default_factory=list)
    # «ru», «en» или «auto»; не передан — язык по умолчанию на сервере.
    language: Literal["ru", "en", "auto"] | None = None


class UpdateMeetingRequest(ApiModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)


class MeetingStatusResponse(ApiModel):
    meeting_id: uuid.UUID
    status: MeetingStatus
    progress: float
    error: str | None
    updated_at: datetime
    minutes_refunded: bool = False


class CancelMeetingResponse(ApiModel):
    """Обработка остановлена, встреча удалена. `minutesCharged` — сколько минут списано за распознанное."""

    minutes_charged: int
