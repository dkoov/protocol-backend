from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ApiError, not_found
from app.models import Meeting, MeetingStatus, Segment, Speaker


def get_segments(
    db: Session, meeting: Meeting, *, cursor: str | None, limit: int
) -> tuple[list[Segment], str | None]:
    """Реплики по порядку. Курсор здесь — просто `start_ms|id` последней реплики страницы."""
    if meeting.status != MeetingStatus.READY:
        raise ApiError(status.HTTP_409_CONFLICT, "not_ready", "Встреча ещё обрабатывается")

    stmt = select(Segment).where(Segment.meeting_id == meeting.id)
    if cursor:
        try:
            c_start, c_id = cursor.split("|", 1)
            c_start_ms = int(c_start)
        except ValueError as e:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_cursor", "Некорректный курсор"
            ) from e
        stmt = stmt.where(
            (Segment.start_ms > c_start_ms) | ((Segment.start_ms == c_start_ms) & (Segment.id > c_id))
        )
    stmt = stmt.order_by(Segment.start_ms, Segment.id).limit(limit + 1)
    items = list(db.scalars(stmt))

    next_cursor = None
    if len(items) > limit:
        items = items[:limit]
        next_cursor = f"{items[-1].start_ms}|{items[-1].id}"
    return items, next_cursor


def rename_speaker(db: Session, meeting: Meeting, speaker_id: str, name: str) -> Speaker:
    speaker = db.get(Speaker, {"meeting_id": meeting.id, "id": speaker_id})
    if speaker is None:
        raise not_found("Спикер не найден")
    speaker.name = name
    db.commit()
    db.refresh(speaker)
    return speaker
