import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field

from app.models import PaymentStatus
from app.schemas.common import ApiModel


class ProductOut(ApiModel):
    id: str
    kind: Literal["subscription", "pack"]
    title: str
    description: str
    price_rub: int
    minutes: int
    days: int


class ProductList(ApiModel):
    items: list[ProductOut]
    # test — оплата учебная, деньги не списываются; приложение показывает об этом плашку.
    provider: Literal["test", "yookassa"]


class CreatePaymentRequest(ApiModel):
    product_id: str = Field(min_length=1, max_length=32)


class PaymentOut(ApiModel):
    id: uuid.UUID
    product_id: str
    amount_rub: int
    status: PaymentStatus
    confirmation_url: str | None
    created_at: datetime
    paid_at: datetime | None
