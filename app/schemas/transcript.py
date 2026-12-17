import uuid

from pydantic import Field

from app.schemas.common import ApiModel
from app.schemas.meeting import SpeakerOut


class SegmentOut(ApiModel):
    id: str
    speaker_id: str
    start_ms: int
    end_ms: int
    text: str


class TranscriptOut(ApiModel):
    meeting_id: uuid.UUID
    speakers: list[SpeakerOut]
    items: list[SegmentOut]
    next_cursor: str | None


class RenameSpeakerRequest(ApiModel):
    name: str = Field(min_length=1, max_length=100)
