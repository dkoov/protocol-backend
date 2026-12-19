"""Пакеты минут и оплата.

Как идёт покупка:
1. Приложение просит `POST /billing/payments` — создаём платёж в статусе `pending`
   и получаем у платёжной системы ссылку на страницу оплаты.
2. Приложение открывает ссылку в браузере, человек платит.
3. Платёжная система возвращает браузер на `/billing/return/{id}` (и отдельно шлёт уведомление
   на `/billing/yookassa/notifications`). Мы сами спрашиваем у неё статус — содержимому
   уведомления не доверяем — и при успехе начисляем минуты.
4. Приложение снова на экране «Тарифы» и опрашивает `GET /billing/payments/{id}`.

Начисление идемпотентно: статус меняется условным UPDATE «pending → succeeded»,
минуты начисляет только тот, кто этот переход сделал. Поэтому возврат браузера, уведомление
и опрос из приложения могут прийти одновременно — минуты всё равно начислятся один раз.
"""

import logging
import math
import uuid
from dataclasses import dataclass

import httpx
from fastapi import status
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ApiError, not_found
from app.models import Payment, PaymentStatus, User
from app.models.common import utcnow

log = logging.getLogger(__name__)

YOOKASSA_API = "https://api.yookassa.ru/v3"


@dataclass(frozen=True)
class Product:
    id: str
    title: str
    description: str
    price_rub: int
    minutes: int


PRODUCTS: dict[str, Product] = {
    p.id: p
    for p in [
        Product("pack_60", "60 минут", "Не сгорают. Тратятся, когда бесплатные закончились.", 139, 60),
        Product("pack_300", "300 минут", "Не сгорают. Минута выходит вдвое дешевле.", 349, 300),
    ]
}


# ---------------------------------------------------------------- списание минут


def charge_minutes(user: User, duration_sec: int) -> tuple[int, int]:
    """Списывает минуты за встречу: сначала месячные, потом купленные. Не хватает — 403.

    Возвращает (из месячных, из купленных) — чтобы при неудачной обработке вернуть ровно столько же.
    """
    minutes = math.ceil(duration_sec / 60)
    user.roll_minutes_period()
    monthly_left = max(0, user.minutes_limit - user.minutes_used)
    from_month = min(minutes, monthly_left)
    from_bonus = minutes - from_month
    if from_bonus > user.bonus_minutes:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "minutes_limit_exceeded",
            "Бесплатные минуты на этот месяц закончились. Лимит обновится 1-го числа следующего месяца"
            if get_settings().billing_provider == "off"
            else "Минуты закончились. Купите пакет в Профиль → Минуты и тарифы",
        )
    user.minutes_used += from_month
    user.bonus_minutes -= from_bonus
    return from_month, from_bonus


def refund_minutes(user: User, meeting) -> None:  # noqa: ANN001 — Meeting, без циклического импорта
    """Возвращает минуты за встречу, которую не удалось обработать. Повторно не возвращает.

    Месячные возвращаются, только если месяц ещё тот же (в новом месяце счётчик и так обнулился).
    """
    if meeting.minutes_refunded:
        return
    user.roll_minutes_period()
    if meeting.minutes_period == user.minutes_period:
        user.minutes_used = max(0, user.minutes_used - meeting.minutes_charged_month)
    user.bonus_minutes += meeting.minutes_charged_bonus
    meeting.minutes_refunded = True


def settle_cancelled(user: User, meeting, recognized_sec: int) -> int:  # noqa: ANN001
    """Обработку остановили: оставляем списанными минуты за уже распознанную речь, остальные возвращаем.

    Распознанное округляется вверх до минуты. Сначала возвращаются купленные минуты, потом месячные
    (месячные — только если месяц тот же). Возвращает, сколько минут в итоге списано.
    """
    charged = meeting.minutes_charged_month + meeting.minutes_charged_bonus
    if meeting.minutes_refunded:
        return 0
    keep = min(charged, math.ceil(max(0, recognized_sec) / 60))
    back = charged - keep
    back_bonus = min(back, meeting.minutes_charged_bonus)
    back_month = back - back_bonus
    user.roll_minutes_period()
    if back_month and meeting.minutes_period == user.minutes_period:
        user.minutes_used = max(0, user.minutes_used - back_month)
    user.bonus_minutes += back_bonus
    meeting.minutes_charged_month -= back_month
    meeting.minutes_charged_bonus -= back_bonus
    return keep


# ---------------------------------------------------------------- платежи


def get_payment(db: Session, payment_id: uuid.UUID, user: User | None = None) -> Payment:
    payment = db.get(Payment, payment_id)
    if payment is None or (user is not None and payment.user_id != user.id):
        raise not_found("Платёж не найден")
    return payment


def create_payment(db: Session, user: User, product_id: str) -> Payment:
    product = PRODUCTS.get(product_id)
    if product is None:
        raise not_found("Такого тарифа нет")
    settings = get_settings()
    if settings.billing_provider == "off":
        raise ApiError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "payments_unavailable",
            "Оплата скоро появится. Пока доступны бесплатные минуты каждый месяц",
        )
    payment = Payment(
        user_id=user.id,
        product_id=product.id,
        amount_rub=product.price_rub,
        provider=settings.billing_provider,
    )
    db.add(payment)
    db.flush()  # нужен id для ссылок
    base = settings.public_base_url.rstrip("/")
    if settings.billing_provider == "yookassa":
        provider_id, url = _yookassa_create(
            payment, product, return_url=f"{base}/v1/billing/return/{payment.id}"
        )
        payment.provider_payment_id = provider_id
        payment.confirmation_url = url
    else:
        payment.confirmation_url = f"{base}/v1/billing/checkout/{payment.id}"
    db.commit()
    db.refresh(payment)
    return payment


def refresh_payment(db: Session, payment: Payment) -> Payment:
    """Для ЮKassa спрашивает актуальный статус и, если оплачено, начисляет минуты."""
    if payment.status != PaymentStatus.PENDING or payment.provider != "yookassa":
        return payment
    if not payment.provider_payment_id:
        return payment
    try:
        new_status = _yookassa_status(payment.provider_payment_id)
    except httpx.HTTPError as e:
        log.warning("ЮKassa не ответила про платёж %s: %s", payment.id, e)
        return payment
    return set_status(db, payment, new_status)


def set_status(db: Session, payment: Payment, new_status: PaymentStatus) -> Payment:
    """Переводит платёж из pending в итоговый статус; при успехе начисляет покупку ровно один раз."""
    if new_status == PaymentStatus.PENDING:
        return payment
    values: dict = {"status": new_status}
    if new_status == PaymentStatus.SUCCEEDED:
        values["paid_at"] = utcnow()
    changed = db.execute(
        update(Payment)
        .where(Payment.id == payment.id, Payment.status == PaymentStatus.PENDING)
        .values(**values)
    ).rowcount
    if changed and new_status == PaymentStatus.SUCCEEDED:
        _grant(db.get(User, payment.user_id), PRODUCTS[payment.product_id])
    db.commit()
    db.refresh(payment)
    return payment


def _grant(user: User, product: Product) -> None:
    user.bonus_minutes += product.minutes


# ---------------------------------------------------------------- ЮKassa


def _yookassa_auth() -> tuple[str, str]:
    s = get_settings()
    if not (s.yookassa_shop_id and s.yookassa_secret_key):
        raise ApiError(
            status.HTTP_503_SERVICE_UNAVAILABLE, "billing_unavailable", "Оплата временно недоступна"
        )
    return s.yookassa_shop_id, s.yookassa_secret_key


def _yookassa_create(payment: Payment, product: Product, return_url: str) -> tuple[str, str]:
    body = {
        "amount": {"value": f"{product.price_rub}.00", "currency": "RUB"},
        "capture": True,
        "confirmation": {"type": "redirect", "return_url": return_url},
        "description": f"Протокол: {product.title}",
        "metadata": {"payment_id": str(payment.id)},
    }
    try:
        r = httpx.post(
            f"{YOOKASSA_API}/payments",
            json=body,
            auth=_yookassa_auth(),
            headers={"Idempotence-Key": str(payment.id)},
            timeout=20,
        )
        r.raise_for_status()
    except httpx.HTTPError as e:
        log.warning("ЮKassa не создала платёж: %s", e)
        raise ApiError(
            status.HTTP_502_BAD_GATEWAY,
            "billing_unavailable",
            "Платёжная система не ответила, попробуйте позже",
        ) from e
    data = r.json()
    return data["id"], data["confirmation"]["confirmation_url"]


def _yookassa_status(provider_id: str) -> PaymentStatus:
    r = httpx.get(f"{YOOKASSA_API}/payments/{provider_id}", auth=_yookassa_auth(), timeout=20)
    r.raise_for_status()
    return {
        "succeeded": PaymentStatus.SUCCEEDED,
        "canceled": PaymentStatus.CANCELED,
    }.get(r.json().get("status"), PaymentStatus.PENDING)
