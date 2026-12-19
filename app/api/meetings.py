import uuid
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Query, Response, UploadFile, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.core.errors import ApiError
from app.models import Task
from app.schemas.meeting import (
    CancelMeetingResponse,
    CreateMeetingRequest,
    MeetingOut,
    MeetingPage,
    MeetingStatusResponse,
    UpdateMeetingRequest,
)
from app.services import export
from app.services import meetings as svc
from app.services.queue import enqueue_processing

router = APIRouter(prefix="/meetings", tags=["meetings"])


def to_meeting_out(m) -> MeetingOut:  # noqa: ANN001
    summary = None
    if m.summary_overview is not None:
        summary = {
            "overview": m.summary_overview,
            "decisions": m.summary_decisions or [],
            "topics": m.summary_topics or [],
        }
    return MeetingOut(
        id=m.id,
        title=m.title,
        started_at=m.started_at,
        duration_sec=m.duration_sec,
        status=m.status,
        created_at=m.created_at,
        speakers=m.speakers,
        summary=summary,
        marks=m.marks or [],
        error=m.error,
        minutes_refunded=m.minutes_refunded,
    )


def to_status(m) -> MeetingStatusResponse:  # noqa: ANN001
    return MeetingStatusResponse(
        meeting_id=m.id,
        status=m.status,
        progress=m.progress,
        error=m.error,
        updated_at=m.updated_at,
        minutes_refunded=m.minutes_refunded,
    )


@router.get("", response_model=MeetingPage)
def list_meetings(
    user: CurrentUser,
    db: DbSession,
    status_filter: Annotated[svc.StatusFilter | None, Query(alias="status")] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> MeetingPage:
    items, next_cursor = svc.list_meetings(
        db, user, status_filter=status_filter, query=q, cursor=cursor, limit=limit
    )
    return MeetingPage(items=items, next_cursor=next_cursor)


@router.post("", response_model=MeetingOut, status_code=status.HTTP_201_CREATED)
def create_meeting(body: CreateMeetingRequest, user: CurrentUser, db: DbSession) -> MeetingOut:
    meeting = svc.create_meeting(
        db,
        user,
        title=body.title,
        started_at=body.started_at,
        duration_sec=body.duration_sec,
        marks=body.marks,
        language=body.language,
    )
    return to_meeting_out(meeting)


@router.get("/{meeting_id}", response_model=MeetingOut)
def get_meeting(meeting_id: uuid.UUID, user: CurrentUser, db: DbSession) -> MeetingOut:
    return to_meeting_out(svc.get_meeting(db, user, meeting_id, with_details=True))


@router.patch("/{meeting_id}", response_model=MeetingOut)
def update_meeting(
    meeting_id: uuid.UUID, body: UpdateMeetingRequest, user: CurrentUser, db: DbSession
) -> MeetingOut:
    meeting = svc.get_meeting(db, user, meeting_id, with_details=True)
    return to_meeting_out(svc.rename_meeting(db, meeting, body.title))


@router.delete("/{meeting_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_meeting(meeting_id: uuid.UUID, user: CurrentUser, db: DbSession) -> None:
    svc.delete_meeting(db, svc.get_meeting(db, user, meeting_id))


@router.post(
    "/{meeting_id}/audio", response_model=MeetingStatusResponse, status_code=status.HTTP_202_ACCEPTED
)
def upload_audio(
    meeting_id: uuid.UUID, file: UploadFile, user: CurrentUser, db: DbSession
) -> MeetingStatusResponse:
    meeting = svc.get_meeting(db, user, meeting_id)
    meeting = svc.attach_audio(
        db, meeting, content_type=file.content_type, stream=file.file, filename=file.filename
    )
    enqueue_processing(meeting.id)
    return to_status(meeting)


@router.post("/{meeting_id}/cancel", response_model=CancelMeetingResponse)
def cancel_processing(meeting_id: uuid.UUID, user: CurrentUser, db: DbSession) -> CancelMeetingResponse:
    """Остановить обработку: встреча удаляется, списываются минуты только за уже распознанную речь."""
    charged = svc.cancel_processing(db, svc.get_meeting(db, user, meeting_id))
    return CancelMeetingResponse(minutes_charged=charged)


@router.get("/{meeting_id}/status", response_model=MeetingStatusResponse)
def get_status(meeting_id: uuid.UUID, user: CurrentUser, db: DbSession) -> MeetingStatusResponse:
    return to_status(svc.get_meeting(db, user, meeting_id))


@router.post(
    "/{meeting_id}/resummarize", response_model=MeetingStatusResponse, status_code=status.HTTP_202_ACCEPTED
)
def resummarize(meeting_id: uuid.UUID, user: CurrentUser, db: DbSession) -> MeetingStatusResponse:
    meeting = svc.start_resummarize(db, svc.get_meeting(db, user, meeting_id))
    enqueue_processing(meeting.id, "resummarize")
    return to_status(meeting)


EXPORT_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}


@router.get(
    "/{meeting_id}/export",
    response_class=Response,
    responses={200: {"content": {t: {} for t in EXPORT_TYPES.values()}}},
)
def export_meeting(
    meeting_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
    fmt: Annotated[Literal["docx", "pdf"], Query(alias="format")] = "docx",
    transcript: bool = True,
    tz: Annotated[str | None, Query(max_length=64)] = None,
) -> Response:
    meeting = svc.get_meeting(db, user, meeting_id, with_details=True)
    if meeting.summary_overview is None:
        raise ApiError(status.HTTP_409_CONFLICT, "not_ready", "Протокол ещё не готов")
    tasks = list(db.scalars(select(Task).where(Task.meeting_id == meeting.id)))
    protocol = export.build_protocol(meeting, tasks, tz=tz, with_transcript=transcript)
    body = export.to_pdf(protocol) if fmt == "pdf" else export.to_docx(protocol)
    name = export.file_name(meeting.title, fmt)
    disposition = f"attachment; filename=\"protocol.{fmt}\"; filename*=UTF-8''{quote(name)}"
    return Response(body, media_type=EXPORT_TYPES[fmt], headers={"Content-Disposition": disposition})
