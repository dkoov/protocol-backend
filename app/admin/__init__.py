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
from sqladmin import Admin
from sqladmin.authentication import AuthenticationBackend, login_required
from sqladmin.i18n import I18nConfig
from sqlalchemy import func, select
from starlette.requests import Request
from starlette.responses import Response

from app.admin.views import MeetingAdmin, PaymentAdmin, UserAdmin
from app.core.config import get_settings
from app.core.db import SessionLocal, engine
from app.core.security import verify_password
from app.models import Meeting, MeetingStatus, Payment, PaymentStatus, User
from app.models.common import utcnow
from app.models.user import current_period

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
