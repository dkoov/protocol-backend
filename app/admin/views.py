"""Представления пользователей, встреч и платежей в SQLAdmin."""

import uuid

from sqladmin import ModelView, action
from sqladmin.filters import BooleanFilter, StaticValuesFilter
from sqladmin.flash import Flash
from sqlalchemy import func, select
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from app.core.db import SessionLocal
from app.core.errors import ApiError
from app.models import Meeting, MeetingStatus, Payment, PaymentStatus, User
from app.services import auth as auth_service


def _minutes(model: User, _attr: str) -> str:
    return f"{model.minutes_used} / {model.minutes_limit}"


class UserAdmin(ModelView, model=User):
    name = "Пользователь"
    name_plural = "Пользователи"
    icon = "fa-solid fa-user"
    column_list = [
        User.name,
        User.email,
        User.email_verified,
        "minutes",
        User.bonus_minutes,
        User.is_admin,
        User.created_at,
    ]
    column_labels = {
        User.name: "Имя",
        User.email: "Почта",
        User.email_verified: "Почта подтверждена",
        "minutes": "Минуты в месяце",
        User.bonus_minutes: "Купленные минуты",
        User.is_admin: "Админ",
        User.created_at: "Создан",
        User.minutes_limit: "Бесплатных минут в месяц",
        User.minutes_used: "Потрачено в месяце",
        User.minutes_period: "Месяц счётчика",
        User.consented_at: "Согласие на обработку данных",
    }
    column_formatters = {"minutes": _minutes}
    column_searchable_list = [User.email, User.name]
    column_sortable_list = [User.created_at, User.name, User.bonus_minutes]
    column_default_sort = (User.created_at, True)
    column_filters = [BooleanFilter(User.is_admin, title="Админ")]
    column_details_list = [
        User.id,
        User.name,
        User.email,
        User.email_verified,
        User.minutes_limit,
        User.minutes_used,
        User.minutes_period,
        User.bonus_minutes,
        User.is_admin,
        User.consented_at,
        User.created_at,
    ]
    column_formatters_detail = {"minutes": _minutes}
    # Менять можно только то, что нужно поддержке: имя, почту (восстановление доступа), минуты, права.
    form_columns = [User.name, User.email, User.minutes_limit, User.bonus_minutes, User.is_admin]
    can_create = False
    can_delete = False
    page_size = 25

    async def on_model_change(self, data: dict, model: User, is_created: bool, request: Request) -> None:
        """Новая почта — когда человек потерял доступ к старой. Проверяем, что адрес не занят."""
        email = (data.get("email") or "").strip().lower() or None
        if email and email != (model.email or ""):
            with SessionLocal() as db:
                taken = db.scalar(select(User.id).where(func.lower(User.email) == email, User.id != model.id))
            if taken:
                raise ValueError(f"Почта {email} уже занята другим аккаунтом")
            # Личность подтвердила поддержка, дальше человек сам задаёт пароль по коду на новую почту.
            data["email_verified"] = True
        data["email"] = email

    @action(
        name="send_password_reset",
        label="Отправить код для смены пароля",
        confirmation_message="Отправить выбранным пользователям письмо с кодом для смены пароля?",
    )
    async def send_password_reset(self, request: Request) -> Response:
        """Пароль никто не видит — он хранится только хешем. Помочь можно так: человек получает
        код на почту и сам задаёт новый пароль в приложении («Забыли пароль?»)."""
        sent, failed = 0, 0
        with SessionLocal() as db:
            for pk in filter(None, request.query_params.get("pks", "").split(",")):
                user = db.get(User, uuid.UUID(pk))
                if user is None or not user.email:
                    failed += 1
                    continue
                try:
                    auth_service.forgot_password(db, email=user.email)
                    sent += 1
                except ApiError:
                    failed += 1
        if sent:
            Flash.success(request, f"Писем с кодом отправлено: {sent}. Код действует 15 минут.")
        if failed:
            Flash.error(request, f"Не отправлено: {failed} (нет почты или почта не работает).")
        back = request.headers.get("referer") or str(request.url_for("admin:list", identity=self.identity))
        return RedirectResponse(back, status_code=303)


class MeetingAdmin(ModelView, model=Meeting):
    name = "Встреча"
    name_plural = "Встречи"
    icon = "fa-solid fa-microphone"
    column_list = [
        Meeting.title,
        Meeting.user,
        Meeting.status,
        Meeting.duration_sec,
        Meeting.language,
        Meeting.created_at,
        Meeting.error,
    ]
    column_labels = {
        Meeting.title: "Название",
        Meeting.user: "Пользователь",
        Meeting.status: "Статус",
        Meeting.duration_sec: "Длительность, с",
        Meeting.language: "Язык",
        Meeting.created_at: "Создана",
        Meeting.error: "Ошибка",
        Meeting.started_at: "Начало",
        Meeting.progress: "Прогресс",
        Meeting.updated_at: "Обновлена",
    }
    column_formatters = {Meeting.user: lambda m, a: m.user.email or m.user.name}
    column_searchable_list = [Meeting.title]
    column_sortable_list = [Meeting.created_at, Meeting.duration_sec, Meeting.status]
    column_default_sort = (Meeting.created_at, True)
    column_filters = [
        StaticValuesFilter(Meeting.status, [(s.value, s.value) for s in MeetingStatus], title="Статус"),
    ]
    # Содержимое встреч (расшифровка, итоги, документы) — личные данные, в админке его нет.
    column_details_list = [
        Meeting.id,
        Meeting.title,
        Meeting.user,
        Meeting.status,
        Meeting.progress,
        Meeting.error,
        Meeting.started_at,
        Meeting.duration_sec,
        Meeting.language,
        Meeting.created_at,
        Meeting.updated_at,
    ]
    column_formatters_detail = column_formatters
    can_create = False
    can_edit = False
    can_delete = False
    can_export = False
    page_size = 25


class PaymentAdmin(ModelView, model=Payment):
    name = "Платёж"
    name_plural = "Платежи"
    icon = "fa-solid fa-ruble-sign"
    column_list = [
        Payment.created_at,
        "user_email",
        Payment.product_id,
        Payment.amount_rub,
        Payment.status,
        Payment.provider,
        Payment.paid_at,
    ]
    column_labels = {
        Payment.created_at: "Создан",
        "user_email": "Пользователь",
        Payment.product_id: "Покупка",
        Payment.amount_rub: "Сумма, ₽",
        Payment.status: "Статус",
        Payment.provider: "Оплата",
        Payment.paid_at: "Оплачен",
        Payment.provider_payment_id: "Номер в ЮKassa",
    }
    column_sortable_list = [Payment.created_at, Payment.amount_rub, Payment.status]
    column_default_sort = (Payment.created_at, True)
    column_filters = [
        StaticValuesFilter(Payment.status, [(s.value, s.value) for s in PaymentStatus], title="Статус"),
        StaticValuesFilter(Payment.provider, [("test", "учебная"), ("yookassa", "ЮKassa")], title="Оплата"),
    ]
    can_create = False
    can_edit = False
    can_delete = False
    page_size = 25
