import enum
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON,
    Boolean,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.models.common import UtcDateTime, new_uuid, utcnow

if TYPE_CHECKING:
    from app.models.task import Task
    from app.models.user import User


class MeetingStatus(enum.StrEnum):
    """Этапы жизни встречи. Значения совпадают с enum в openapi.yaml."""

    UPLOADING = "uploading"
    UPLOADED = "uploaded"
    TRANSCRIBING = "transcribing"
    DIARIZING = "diarizing"
    SUMMARIZING = "summarizing"
    READY = "ready"
    FAILED = "failed"

    @property
    def is_processing(self) -> bool:
        return self in PROCESSING_STATUSES


PROCESSING_STATUSES = frozenset(
    {
        MeetingStatus.UPLOADING,
        MeetingStatus.UPLOADED,
        MeetingStatus.TRANSCRIBING,
        MeetingStatus.DIARIZING,
        MeetingStatus.SUMMARIZING,
    }
)


class Meeting(Base):
    __tablename__ = "meetings"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    started_at: Mapped[datetime] = mapped_column(UtcDateTime)
    duration_sec: Mapped[int] = mapped_column(Integer)
    status: Mapped[MeetingStatus] = mapped_column(String(20), default=MeetingStatus.UPLOADING, index=True)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    marks: Mapped[list[int]] = mapped_column(JSON, default=list)
    # Сколько минут списано за встречу: из месячных и из купленных, в каком месяце.
    # Если распознать речь не удалось — минуты возвращаются, minutes_refunded = True.
    minutes_charged_month: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    minutes_charged_bonus: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    minutes_period: Mapped[str] = mapped_column(String(7), default="", server_default="")
    minutes_refunded: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # Язык записи: «ru», «en»…; пустая строка — определить автоматически, None — как на сервере.
    language: Mapped[str | None] = mapped_column(String(8), nullable=True)

    audio_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    audio_content_type: Mapped[str | None] = mapped_column(String(100), nullable=True)

    summary_overview: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_decisions: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    # Подробный протокол: [{"title": ..., "summary": ...}, ...]
    summary_topics: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)

    user: Mapped["User"] = relationship(back_populates="meetings")
    speakers: Mapped[list["Speaker"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan", order_by="Speaker.color_index"
    )
    segments: Mapped[list["Segment"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan", order_by="Segment.start_ms"
    )
    tasks: Mapped[list["Task"]] = relationship(back_populates="meeting", cascade="all, delete-orphan")
    documents: Mapped[list["MeetingDocument"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan", order_by="MeetingDocument.created_at"
    )

    __table_args__ = (Index("ix_meetings_user_started", "user_id", "started_at"),)


class Speaker(Base):
    """Спикер, выделенный диаризацией. Идентификатор уникален внутри встречи (`spk_0`, `spk_1`...)."""

    __tablename__ = "speakers"

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), primary_key=True
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    color_index: Mapped[int] = mapped_column(Integer)

    meeting: Mapped[Meeting] = relationship(back_populates="speakers")


class Segment(Base):
    """Реплика расшифровки."""

    __tablename__ = "segments"

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meetings.id", ondelete="CASCADE"), primary_key=True
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    speaker_id: Mapped[str] = mapped_column(String(32))
    start_ms: Mapped[int] = mapped_column(Integer)
    end_ms: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)

    meeting: Mapped[Meeting] = relationship(back_populates="segments")

    __table_args__ = (
        ForeignKeyConstraint(
            ["meeting_id", "speaker_id"], ["speakers.meeting_id", "speakers.id"], ondelete="CASCADE"
        ),
        Index("ix_segments_meeting_start", "meeting_id", "start_ms"),
    )


class MeetingDocument(Base):
    """Документ к встрече. Храним только извлечённый текст — сам файл серверу не нужен."""

    __tablename__ = "meeting_documents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meetings.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)

    meeting: Mapped[Meeting] = relationship(back_populates="documents")

    @property
    def char_count(self) -> int:
        return len(self.text)
