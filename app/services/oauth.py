"""Вход через VK ID и Яндекс ID.

Схема для мобильного приложения, все секреты — только на сервере:
1. Приложение открывает в браузере `GET /v1/auth/oauth/{provider}/start`.
2. Сервер создаёт state и секретный code_verifier (PKCE) и перенаправляет на страницу входа VK/Яндекса.
3. Провайдер возвращает браузер на `.../callback?code=...&state=...`. Сервер меняет код на токен провайдера,
   узнаёт пользователя, находит или создаёт аккаунт и выдаёт одноразовый код.
4. Страница callback открывает приложение по ссылке `protokol://auth?code=...`.
5. Приложение меняет одноразовый код на наши токены: `POST /v1/auth/oauth/exchange`.

Документация: https://id.vk.ru/about/business/go/docs/ru/vkid/latest/vk-id/connection/api-description
и https://yandex.ru/dev/id/doc/ru/codes/code-url.
"""

import base64
import hashlib
import logging
import secrets
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlencode

import httpx
from fastapi import status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.errors import ApiError
from app.models import OAuthState, User, UserIdentity
from app.models.common import utcnow

log = logging.getLogger(__name__)

STATE_TTL = timedelta(minutes=10)
PROVIDERS = ("vk", "yandex")


@dataclass
class ExternalUser:
    subject: str
    name: str
    email: str | None


class OAuthFailed(Exception):
    """Вход у провайдера не удался; текст показывается пользователю."""


def enabled_providers(settings: Settings | None = None) -> dict[str, bool]:
    s = settings or get_settings()
    return {"vk": bool(s.vk_client_id), "yandex": bool(s.yandex_client_id and s.yandex_client_secret)}


def redirect_uri(provider: str) -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/v1/auth/oauth/{provider}/callback"


def _check_provider(provider: str) -> None:
    if provider not in PROVIDERS or not enabled_providers()[provider]:
        raise ApiError(status.HTTP_404_NOT_FOUND, "provider_disabled", "Этот способ входа не настроен")


def start(db: Session, provider: str) -> str:
    """Возвращает адрес страницы входа провайдера."""
    _check_provider(provider)
    settings = get_settings()
    db.execute(delete(OAuthState).where(OAuthState.created_at < utcnow() - STATE_TTL))
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    db.add(OAuthState(state=state, provider=provider, code_verifier=verifier))
    db.commit()
    common = {
        "response_type": "code",
        "redirect_uri": redirect_uri(provider),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if provider == "vk":
        return "https://id.vk.ru/authorize?" + urlencode(
            {**common, "client_id": settings.vk_client_id, "scope": "email"}
        )
    return "https://oauth.yandex.ru/authorize?" + urlencode(
        {**common, "client_id": settings.yandex_client_id, "force_confirm": "no"}
    )


def callback(db: Session, provider: str, *, code: str, state: str, device_id: str | None) -> User:
    """Обменивает код провайдера на пользователя «Протокола». Бросает OAuthFailed с понятным текстом."""
    _check_provider(provider)
    saved = db.get(OAuthState, state)
    if saved is None or saved.provider != provider or saved.created_at < utcnow() - STATE_TTL:
        raise OAuthFailed("Ссылка входа устарела. Попробуйте ещё раз")
    verifier = saved.code_verifier
    db.delete(saved)
    db.commit()
    try:
        external = _fetch_user(provider, code=code, state=state, verifier=verifier, device_id=device_id)
    except httpx.HTTPError as e:
        log.warning("oauth %s: сеть: %s", provider, e)
        raise OAuthFailed("Сервис входа не ответил. Попробуйте ещё раз") from e
    return _find_or_create_user(db, provider, external)


def _fetch_user(
    provider: str, *, code: str, state: str, verifier: str, device_id: str | None
) -> ExternalUser:
    settings = get_settings()
    with httpx.Client(timeout=15) as http:
        if provider == "vk":
            form = {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "client_id": settings.vk_client_id,
                "device_id": device_id or "",
                "redirect_uri": redirect_uri("vk"),
                "state": state,
            }
            if settings.vk_service_token:
                form["service_token"] = settings.vk_service_token
            token = http.post("https://id.vk.ru/oauth2/auth", data=form).json()
            access = token.get("access_token")
            if not access:
                log.warning("vk token error: %s", token.get("error_description") or token.get("error"))
                raise OAuthFailed("VK ID не подтвердил вход")
            info = http.post(
                "https://id.vk.ru/oauth2/user_info",
                data={"client_id": settings.vk_client_id, "access_token": access},
            ).json()
            user = info.get("user") or {}
            if not user.get("user_id"):
                raise OAuthFailed("VK ID не отдал данные пользователя")
            name = (
                " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x) or "Пользователь VK"
            )
            return ExternalUser(str(user["user_id"]), name, (user.get("email") or None))

        token = http.post(
            "https://oauth.yandex.ru/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "client_id": settings.yandex_client_id,
                "client_secret": settings.yandex_client_secret,
            },
        ).json()
        access = token.get("access_token")
        if not access:
            log.warning("yandex token error: %s", token.get("error_description") or token.get("error"))
            raise OAuthFailed("Яндекс ID не подтвердил вход")
        info = http.get(
            "https://login.yandex.ru/info",
            params={"format": "json"},
            headers={"Authorization": f"OAuth {access}"},
        ).json()
        if not info.get("id"):
            raise OAuthFailed("Яндекс ID не отдал данные пользователя")
        name = (
            info.get("real_name") or info.get("display_name") or info.get("login") or "Пользователь Яндекса"
        )
        return ExternalUser(str(info["id"]), name, (info.get("default_email") or None))


def _find_or_create_user(db: Session, provider: str, ext: ExternalUser) -> User:
    identity = db.scalar(
        select(UserIdentity).where(UserIdentity.provider == provider, UserIdentity.subject == ext.subject)
    )
    if identity is not None:
        user = db.get(User, identity.user_id)
        if user is not None:
            return user
    email = ext.email.lower() if ext.email else None
    user = db.scalar(select(User).where(User.email == email)) if email else None
    if user is None:
        user = User(
            name=ext.name[:100],
            email=email,
            email_verified=email is not None,
            minutes_limit=get_settings().default_minutes_limit,
        )
        db.add(user)
        db.flush()
    elif not user.email_verified:
        # Почту подтвердил VK/Яндекс — значит, она принадлежит этому человеку. Пароль у неподтверждённой
        # регистрации мог задать кто угодно (почту ведь не подтвердили), поэтому его стираем:
        # иначе чужой человек, заранее зарегистрировавший эту почту, получил бы доступ к аккаунту.
        user.email_verified = True
        user.password_hash = None
    db.add(UserIdentity(user_id=user.id, provider=provider, subject=ext.subject))
    db.commit()
    db.refresh(user)
    return user
