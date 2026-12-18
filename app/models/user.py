import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.models.common import UtcDateTime, new_uuid, utcnow


def current_period() -> str:
    return utcnow().strftime("%Y-%m")


if TYPE_CHECKING:
    from app.models.meeting import Meeting
    from app.models.task import Task


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(128))
    minutes_used: Mapped[int] = mapped_column(Integer, default=0)
    minutes_limit: Mapped[int] = mapped_column(Integer, default=15)
    # Месяц, за который посчитаны minutes_used, в виде "2026-11". Сменился месяц — счётчик обнуляется.
    minutes_period: Mapped[str] = mapped_column(
        String(7), default=lambda: current_period(), server_default=""
    )

    def roll_minutes_period(self) -> None:
        """Новый месяц — новые минуты. Вызывается перед чтением или списанием минут."""
        period = current_period()
        if self.minutes_period != period:
            self.minutes_period = period
            self.minutes_used = 0

    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)

    meetings: Mapped[list["Meeting"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    tasks: Mapped[list["Task"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    refresh_tokens: Mapped[list["RefreshToken"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class RefreshToken(Base):
    """Выданный refresh-токен. Храним только хеш; при использовании помечаем отозванным."""

    __tablename__ = "refresh_tokens"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)

    user: Mapped[User] = relationship(back_populates="refresh_tokens")
