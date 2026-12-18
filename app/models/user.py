import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, ForeignKey, Integer, String, UniqueConstraint, Uuid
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
    # Почты может не быть, если при входе через Яндекс человек не дал доступ к ней.
    email: Mapped[str | None] = mapped_column(String(254), unique=True, index=True, nullable=True)
    # Подтверждена ли почта кодом (или пришла подтверждённой от Яндекса).
    # Новая почта, которую пользователь подтверждает кодом из письма (смена почты в профиле).
    pending_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default="1")
    # Пароля нет у тех, кто входит только через Яндекс.
    password_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    minutes_used: Mapped[int] = mapped_column(Integer, default=0)
    minutes_limit: Mapped[int] = mapped_column(Integer, default=20)
    # Месяц, за который посчитаны minutes_used, в виде "2026-11". Сменился месяц — счётчик обнуляется.
    minutes_period: Mapped[str] = mapped_column(
        String(7), default=lambda: current_period(), server_default=""
    )
    # Купленные пакеты минут: не сгорают, тратятся, когда месячные закончились.
    bonus_minutes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Когда дано согласие на обработку данных и принято соглашение (галочки при регистрации
    # или нажатие «Войти с Яндекс ID» с предупреждением под кнопкой).
    consented_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    # Доступ в админку (/admin). Выдаётся командой `python -m app.admin.make_admin <почта>`.
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")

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


class AuthCode(Base):
    """Одноразовый код: подтверждение почты, сброс пароля или обмен после входа через Яндекс.

    Храним только хеш. Коды из письма — 6 цифр, живут 15 минут, не больше 5 попыток ввода.
    """

    __tablename__ = "auth_codes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[str] = mapped_column(String(20))  # verify_email | reset_password | oauth
    code_hash: Mapped[str] = mapped_column(String(64), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime)
    used_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class UserIdentity(Base):
    """Привязка внешнего аккаунта (Яндекс ID) к пользователю."""

    __tablename__ = "user_identities"
    __table_args__ = (UniqueConstraint("provider", "subject"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(20))
    subject: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class OAuthState(Base):
    """Начатый вход через Яндекс: state из адреса и секретный code_verifier (PKCE) — только на сервере."""

    __tablename__ = "oauth_states"

    state: Mapped[str] = mapped_column(String(100), primary_key=True)
    provider: Mapped[str] = mapped_column(String(20))
    code_verifier: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
