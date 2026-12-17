import html
import uuid
from typing import Annotated

from fastapi import APIRouter, Form, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.core.config import get_settings
from app.core.errors import ApiError
from app.models import Payment, PaymentStatus
from app.schemas.billing import CreatePaymentRequest, PaymentOut, ProductList, ProductOut
from app.services import billing

router = APIRouter(prefix="/billing", tags=["billing"])


@router.get("/products", response_model=ProductList)
def list_products(user: CurrentUser) -> ProductList:
    items = [ProductOut.model_validate(p) for p in billing.PRODUCTS.values()]
    return ProductList(items=items, provider=get_settings().billing_provider)


@router.post("/payments", response_model=PaymentOut, status_code=status.HTTP_201_CREATED)
def create_payment(body: CreatePaymentRequest, user: CurrentUser, db: DbSession) -> PaymentOut:
    return billing.create_payment(db, user, body.product_id)


@router.get("/payments/{payment_id}", response_model=PaymentOut)
def get_payment(payment_id: uuid.UUID, user: CurrentUser, db: DbSession) -> PaymentOut:
    return billing.refresh_payment(db, billing.get_payment(db, payment_id, user))


# ---------------------------------------------------------------- страницы для браузера (без токена)


@router.get("/checkout/{payment_id}", response_class=HTMLResponse, include_in_schema=False)
def test_checkout(payment_id: uuid.UUID, db: DbSession) -> Response:
    """Учебная страница оплаты: две кнопки вместо карты. Работает только при BILLING_PROVIDER=test."""
    payment = _test_payment(db, payment_id)
    product = billing.PRODUCTS[payment.product_id]
    if payment.status != PaymentStatus.PENDING:
        return RedirectResponse(f"../return/{payment.id}", status.HTTP_303_SEE_OTHER)
    body = f"""<h1>{html.escape(product.title)}</h1>
<p class="price">{product.price_rub} ₽</p>
<p class="note">Учебная оплата: деньги не списываются, карта не нужна.</p>
<form method="post"><button name="action" value="pay">Оплатить</button>
<button name="action" value="cancel" class="secondary">Отменить</button></form>"""
    return HTMLResponse(_page(body))


@router.post("/checkout/{payment_id}", include_in_schema=False)
def test_checkout_submit(
    payment_id: uuid.UUID, db: DbSession, action: Annotated[str, Form()]
) -> RedirectResponse:
    payment = _test_payment(db, payment_id)
    new = PaymentStatus.SUCCEEDED if action == "pay" else PaymentStatus.CANCELED
    billing.set_status(db, payment, new)
    return RedirectResponse(f"../return/{payment.id}", status.HTTP_303_SEE_OTHER)


@router.get("/return/{payment_id}", response_class=HTMLResponse, include_in_schema=False)
def payment_return(payment_id: uuid.UUID, db: DbSession) -> HTMLResponse:
    """Сюда браузер приходит после оплаты. Показываем итог и возвращаем в приложение."""
    payment = billing.refresh_payment(db, billing.get_payment(db, payment_id))
    title = {
        PaymentStatus.SUCCEEDED: "Оплата прошла",
        PaymentStatus.CANCELED: "Оплата отменена",
        PaymentStatus.PENDING: "Ждём подтверждения оплаты",
    }[payment.status]
    target = f"{get_settings().app_billing_redirect}?payment={payment.id}"
    href = html.escape(target, quote=True)
    body = f"""<h1>{title}</h1>
<a class="button" id="go" href="{href}">Вернуться в приложение</a>
<script>setTimeout(function(){{location.replace(document.getElementById("go").href)}}, 600)</script>"""
    return HTMLResponse(_page(body))


@router.post("/yookassa/notifications", include_in_schema=False)
async def yookassa_notification(request: Request, db: DbSession) -> dict:
    """Уведомление ЮKassa. Берём из него только номер платежа, статус спрашиваем у ЮKassa сами."""
    try:
        provider_id = str((await request.json())["object"]["id"])
    except (ValueError, KeyError, TypeError):
        return {"ok": False}
    payment = db.scalar(select(Payment).where(Payment.provider_payment_id == provider_id))
    if payment is not None:
        billing.refresh_payment(db, payment)
    return {"ok": True}


def _test_payment(db, payment_id: uuid.UUID) -> Payment:  # noqa: ANN001
    payment = billing.get_payment(db, payment_id)
    if payment.provider != "test" or get_settings().billing_provider != "test":
        raise ApiError(status.HTTP_404_NOT_FOUND, "not_found", "Платёж не найден")
    return payment


def _page(body: str) -> str:
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Протокол — оплата</title>
<style>body{{font-family:sans-serif;display:flex;min-height:90vh;align-items:center;justify-content:center;
background:#f6f7fb;margin:0;text-align:center;color:#1f2937}}main{{background:#fff;padding:32px 28px;
border-radius:20px;max-width:340px;width:85%;box-shadow:0 4px 24px #0001}}h1{{font-size:22px;margin:0 0 8px}}
.price{{font-size:34px;font-weight:700;margin:8px 0}}.note{{color:#6b7280;font-size:14px}}
button,.button{{display:block;width:100%;box-sizing:border-box;margin-top:12px;padding:14px;border:0;
border-radius:12px;background:#4f46e5;color:#fff;font-size:17px;text-decoration:none}}
.secondary{{background:#eef0f6;color:#374151}}</style></head><body><main>{body}</main></body></html>"""
