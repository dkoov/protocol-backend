import enum
import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.models.common import UtcDateTime, new_uuid, utcnow


class PaymentStatus(enum.StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    CANCELED = "canceled"


class Payment(Base):
    """Покупка тарифа или пакета минут. Минуты начисляются в момент перехода в `succeeded`."""

    __tablename__ = "payments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[str] = mapped_column(String(32))
    amount_rub: Mapped[int] = mapped_column(Integer)
    status: Mapped[PaymentStatus] = mapped_column(String(20), default=PaymentStatus.PENDING)
    provider: Mapped[str] = mapped_column(String(20))
    # Номер платежа у ЮKassa; у тестовой оплаты пусто.
    provider_payment_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    confirmation_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    paid_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)

    user = relationship("User", lazy="joined")

    @property
    def user_email(self) -> str:
        return (self.user.email or self.user.name) if self.user else ""
