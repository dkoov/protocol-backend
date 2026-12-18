"""Админка на SQLAdmin: https://<сервер>/protokol/admin/.

Что видно: пользователи (тариф, минуты), встречи (только служебные поля — текст расшифровки
и итоги админ не видит), платежи и сводная статистика. Удалять пользователей отсюда нельзя:
у пользователя ещё есть файлы на диске, для этого есть «Удалить аккаунт» в приложении.

Войти может только пользователь с `is_admin` и паролем (вход через Яндекс тут не работает).
Защита: только HTTPS, пароль проверяется по bcrypt-хешу, сессия в подписанной cookie (HttpOnly,
SameSite=Strict, 8 часов), права перепроверяются на каждый запрос, после 5 неверных паролей
с одного адреса вход закрыт на 15 минут.
"""

import asyncio
import time
import uuid
from datetime import timedelta
from pathlib import Path

from fastapi import FastAPI
from sqladmin import Admin, ModelView, action
from sqladmin.authentication import AuthenticationBackend, login_required
from sqladmin.filters import BooleanFilter, StaticValuesFilter
from sqladmin.flash import Flash
from sqladmin.i18n import I18nConfig
from sqlalchemy import func, select
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from app.core.config import get_settings
from app.core.db import SessionLocal, engine
from app.core.errors import ApiError
from app.core.security import verify_password
from app.models import Meeting, MeetingStatus, Payment, PaymentStatus, User
from app.models.common import utcnow
from app.models.user import current_period
from app.services import auth as auth_service

TEMPLATES = Path(__file__).parent / "templates"
SESSION_KEY = "admin_user_id"

# Подбор пароля: после 5 неудачных попыток с одного адреса вход закрыт на 15 минут.
MAX_FAILURES = 5
FAILURE_WINDOW_SEC = 15 * 60
_failures: dict[str, list[float]] = {}


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def _is_blocked(ip: str) -> bool:
    now = time.monotonic()
    recent = [t for t in _failures.get(ip, []) if now - t < FAILURE_WINDOW_SEC]
    _failures[ip] = recent
    return len(recent) >= MAX_FAILURES


class AdminAuth(AuthenticationBackend):
    async def login(self, request: Request) -> bool:
        ip = _client_ip(request)
        if _is_blocked(ip):
            await asyncio.sleep(1)
            return False
        form = await request.form()
        email = str(form.get("username", "")).strip().lower()
        password = str(form.get("password", ""))
        with SessionLocal() as db:
            user = db.scalar(select(User).where(func.lower(User.email) == email))
            ok = (
                user is not None
                and user.is_admin
                and user.password_hash is not None
                and verify_password(password, user.password_hash)
            )
        if not ok:
            _failures.setdefault(ip, []).append(time.monotonic())
            await asyncio.sleep(1)  # перебор паролей становится медленным
            return False
        _failures.pop(ip, None)
        request.session[SESSION_KEY] = str(user.id)
        return True

    async def logout(self, request: Request) -> bool:
        request.session.clear()
        return True

    async def authenticate(self, request: Request) -> bool:
        raw = request.session.get(SESSION_KEY)
        if not raw:
            return False
        # Права проверяем на каждый запрос: сняли is_admin — доступ пропал сразу.
        with SessionLocal() as db:
            user = db.get(User, uuid.UUID(raw))
            return user is not None and user.is_admin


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


class ProtokolAdmin(Admin):
    """Главная страница админки — сводная статистика."""

    @login_required
    async def index(self, request: Request) -> Response:
        context = {"stats": collect_stats()}
        return await self.templates.TemplateResponse(request, "stats.html", context=context)


def collect_stats() -> dict:
    """Цифры для главной страницы админки."""
    now = utcnow()
    week_ago = now - timedelta(days=7)
    period = current_period()
    with SessionLocal() as db:
        count = lambda stmt: db.scalar(stmt) or 0  # noqa: E731
        by_status = dict(db.execute(select(Meeting.status, func.count()).group_by(Meeting.status)).all())
        return {
            "users": count(select(func.count()).select_from(User)),
            "users_week": count(select(func.count()).select_from(User).where(User.created_at >= week_ago)),
            "meetings": sum(by_status.values()),
            "ready": by_status.get(MeetingStatus.READY, 0),
            "failed": by_status.get(MeetingStatus.FAILED, 0),
            "processing": sum(v for k, v in by_status.items() if MeetingStatus(k).is_processing),
            "minutes_month": count(select(func.sum(User.minutes_used)).where(User.minutes_period == period)),
            "hours_total": round(count(select(func.sum(Meeting.duration_sec))) / 3600, 1),
            "payments": count(
                select(func.count()).select_from(Payment).where(Payment.status == PaymentStatus.SUCCEEDED)
            ),
            "revenue": count(
                select(func.sum(Payment.amount_rub)).where(Payment.status == PaymentStatus.SUCCEEDED)
            ),
            "test_billing": get_settings().billing_provider == "test",
        }


def setup_admin(app: FastAPI) -> Admin:
    settings = get_settings()
    admin = ProtokolAdmin(
        app,
        engine,
        session_maker=SessionLocal,
        base_url="/admin",
        title="Протокол — админка",
        templates_dir=str(TEMPLATES),
        authentication_backend=AdminAuth(
            secret_key=settings.jwt_secret,
            max_age=8 * 3600,
            https_only=settings.public_base_url.startswith("https"),
            same_site="strict",
        ),
        i18n_config=I18nConfig(default_locale="ru", language_header_name=None),
    )
    admin.add_view(UserAdmin)
    admin.add_view(MeetingAdmin)
    admin.add_view(PaymentAdmin)
    return admin
