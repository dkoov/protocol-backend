import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, DbSession
from app.schemas.meeting import SpeakerOut
from app.schemas.transcript import RenameSpeakerRequest, TranscriptOut
from app.services import meetings as meetings_svc
from app.services import transcript as svc

router = APIRouter(prefix="/meetings/{meeting_id}", tags=["transcript"])


@router.get("/transcript", response_model=TranscriptOut)
def get_transcript(
    meeting_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> TranscriptOut:
    meeting = meetings_svc.get_meeting(db, user, meeting_id, with_details=True)
    items, next_cursor = svc.get_segments(db, meeting, cursor=cursor, limit=limit)
    return TranscriptOut(
        meeting_id=meeting.id, speakers=meeting.speakers, items=items, next_cursor=next_cursor
    )


@router.patch("/speakers/{speaker_id}", response_model=SpeakerOut)
def rename_speaker(
    meeting_id: uuid.UUID, speaker_id: str, body: RenameSpeakerRequest, user: CurrentUser, db: DbSession
) -> SpeakerOut:
    meeting = meetings_svc.get_meeting(db, user, meeting_id)
    return svc.rename_speaker(db, meeting, speaker_id, body.name)
