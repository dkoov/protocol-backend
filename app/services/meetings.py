import uuid
from datetime import datetime
from typing import BinaryIO, Literal

from fastapi import status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.errors import ApiError, not_found
from app.models import PROCESSING_STATUSES, Meeting, MeetingStatus, User
from app.models.common import utcnow
from app.services import billing, storage
from app.services.pagination import decode_cursor, encode_cursor

# Короче этого речь не распознать — такую запись не принимаем и минуты не списываем.
MIN_DURATION_SEC = 15

StatusFilter = Literal["ready", "processing", "failed"]


def get_meeting(db: Session, user: User, meeting_id: uuid.UUID, *, with_details: bool = False) -> Meeting:
    stmt = select(Meeting).where(Meeting.id == meeting_id, Meeting.user_id == user.id)
    if with_details:
        stmt = stmt.options(selectinload(Meeting.speakers))
    meeting = db.scalar(stmt)
    if meeting is None:
        raise not_found("Встреча не найдена")
    return meeting


def list_meetings(
    db: Session,
    user: User,
    *,
    status_filter: StatusFilter | None,
    query: str | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[Meeting], str | None]:
    stmt = select(Meeting).where(Meeting.user_id == user.id)

    if status_filter == "ready":
        stmt = stmt.where(Meeting.status == MeetingStatus.READY)
    elif status_filter == "failed":
        stmt = stmt.where(Meeting.status == MeetingStatus.FAILED)
    elif status_filter == "processing":
        stmt = stmt.where(Meeting.status.in_([s.value for s in PROCESSING_STATUSES]))

    if query and query.strip():
        stmt = stmt.where(func.lower(Meeting.title).contains(query.strip().lower()))

    if cursor:
        c_ts, c_id = decode_cursor(cursor)
        stmt = stmt.where(or_(Meeting.started_at < c_ts, and_(Meeting.started_at == c_ts, Meeting.id < c_id)))

    stmt = stmt.order_by(Meeting.started_at.desc(), Meeting.id.desc()).limit(limit + 1)
    items = list(db.scalars(stmt))

    next_cursor = None
    if len(items) > limit:
        items = items[:limit]
        last = items[-1]
        next_cursor = encode_cursor(last.started_at, last.id)
    return items, next_cursor


def create_meeting(
    db: Session,
    user: User,
    *,
    title: str,
    started_at: datetime,
    duration_sec: int,
    marks: list[int],
    language: str | None = None,
) -> Meeting:
    if duration_sec < MIN_DURATION_SEC:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "recording_too_short",
            f"Запись слишком короткая: нужно хотя бы {MIN_DURATION_SEC} секунд речи",
        )
    from_month, from_bonus = billing.charge_minutes(user, duration_sec)
    meeting = Meeting(
        minutes_charged_month=from_month,
        minutes_charged_bonus=from_bonus,
        minutes_period=user.minutes_period,
        user_id=user.id,
        title=title,
        started_at=started_at,
        duration_sec=duration_sec,
        marks=sorted(marks),
        status=MeetingStatus.UPLOADING,
        language="" if language == "auto" else language,
    )
    db.add(meeting)
    db.commit()
    db.refresh(meeting)
    return meeting


def rename_meeting(db: Session, meeting: Meeting, title: str | None) -> Meeting:
    if title is not None:
        meeting.title = title
        db.commit()
        db.refresh(meeting)
    return meeting


def delete_meeting(db: Session, meeting: Meeting) -> None:
    storage.delete_file(meeting.audio_path)
    db.delete(meeting)
    db.commit()


def recognized_seconds(meeting: Meeting) -> int:
    """Сколько секунд записи ИИ уже распознал.

    Запись распознаётся кусками, прогресс этапа — доля готовых кусков.
    """
    if meeting.status == MeetingStatus.TRANSCRIBING:
        return int(meeting.duration_sec * max(0.0, min(1.0, meeting.progress)))
    if meeting.status in (MeetingStatus.DIARIZING, MeetingStatus.SUMMARIZING):
        return meeting.duration_sec
    return 0


def cancel_processing(db: Session, meeting: Meeting) -> int:
    """Останавливает обработку и удаляет встречу. Минуты списываются только за уже распознанное.

    Фоновая обработка заметит удаление на следующем шаге и сама остановится.
    Возвращает, сколько минут списано.
    """
    if not MeetingStatus(meeting.status).is_processing or meeting.summary_overview is not None:
        raise ApiError(status.HTTP_409_CONFLICT, "not_processing", "Обработка уже закончилась")
    charged = billing.settle_cancelled(meeting.user, meeting, recognized_seconds(meeting))
    delete_meeting(db, meeting)
    return charged


def attach_audio(
    db: Session, meeting: Meeting, *, content_type: str | None, stream: BinaryIO, filename: str | None = None
) -> Meeting:
    """Сохраняет файл, переводит встречу в `uploaded`. Постановку в очередь делает вызывающий код."""
    if meeting.status != MeetingStatus.UPLOADING:
        raise ApiError(status.HTTP_409_CONFLICT, "audio_already_uploaded", "Аудио уже загружено")
    media_type = storage.media_type_for(content_type, filename)
    if media_type is None:
        raise ApiError(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "unsupported_media_type", storage.SUPPORTED_FORMATS_TEXT
        )
    try:
        path = storage.save_audio(
            meeting.user_id, meeting.id, media_type, stream, max_bytes=get_settings().max_upload_bytes
        )
    except storage.FileTooLarge as e:
        raise ApiError(
            status.HTTP_413_CONTENT_TOO_LARGE,
            "file_too_large",
            f"Максимальный размер файла — {get_settings().max_upload_mb} МБ",
        ) from e
    meeting.audio_path = str(path)
    meeting.audio_content_type = media_type
    meeting.status = MeetingStatus.UPLOADED
    meeting.progress = 0.0
    meeting.updated_at = utcnow()
    db.commit()
    db.refresh(meeting)
    return meeting


def start_resummarize(db: Session, meeting: Meeting) -> Meeting:
    """Переводит готовую встречу в пересчёт итогов. Очередь ставит вызывающий код."""
    if meeting.status != MeetingStatus.READY or meeting.summary_overview is None:
        raise ApiError(status.HTTP_409_CONFLICT, "not_ready", "Встреча ещё обрабатывается")
    meeting.status = MeetingStatus.SUMMARIZING
    meeting.progress = 0.0
    meeting.error = None
    meeting.updated_at = utcnow()
    db.commit()
    db.refresh(meeting)
    return meeting
