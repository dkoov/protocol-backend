import html
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Query, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from app.api.deps import CurrentUser, DbSession
from app.core.config import get_settings
from app.schemas.auth import (
    AuthProviders,
    AuthResponse,
    EmailRequest,
    LoginRequest,
    OAuthExchangeRequest,
    RefreshRequest,
    RegisterPending,
    RegisterRequest,
    ResetPasswordRequest,
    TokenPair,
    VerifyEmailRequest,
)
from app.services import auth as auth_service
from app.services import codes, oauth

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    responses={202: {"model": RegisterPending, "description": "Нужно подтвердить почту кодом из письма"}},
)
def register(body: RegisterRequest, db: DbSession):  # noqa: ANN201 — два варианта ответа
    user = auth_service.register(
        db,
        name=body.name,
        email=body.email,
        password=body.password,
        consent_given=body.consent_given,
        terms_accepted=body.terms_accepted,
    )
    if not user.email_verified:
        pending = RegisterPending(email=user.email)
        return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=pending.model_dump(mode="json"))
    return AuthResponse(user=user, tokens=auth_service.issue_tokens(db, user))


@router.post("/login", response_model=AuthResponse)
def login(body: LoginRequest, db: DbSession) -> AuthResponse:
    user = auth_service.login(db, email=body.email, password=body.password)
    return AuthResponse(user=user, tokens=auth_service.issue_tokens(db, user))


@router.post("/email/verify", response_model=AuthResponse)
def verify_email(body: VerifyEmailRequest, db: DbSession) -> AuthResponse:
    user = auth_service.verify_email(db, email=body.email, code=body.code)
    return AuthResponse(user=user, tokens=auth_service.issue_tokens(db, user))


@router.post("/email/resend", status_code=status.HTTP_204_NO_CONTENT)
def resend_code(body: EmailRequest, db: DbSession) -> None:
    auth_service.resend_verification(db, email=body.email)


@router.post("/password/forgot", status_code=status.HTTP_204_NO_CONTENT)
def forgot_password(body: EmailRequest, db: DbSession) -> None:
    auth_service.forgot_password(db, email=body.email)


@router.post("/password/reset", response_model=AuthResponse)
def reset_password(body: ResetPasswordRequest, db: DbSession) -> AuthResponse:
    user = auth_service.reset_password(db, email=body.email, code=body.code, new_password=body.new_password)
    return AuthResponse(user=user, tokens=auth_service.issue_tokens(db, user))


@router.post("/refresh", response_model=TokenPair)
def refresh(body: RefreshRequest, db: DbSession) -> TokenPair:
    return auth_service.refresh(db, body.refresh_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(body: RefreshRequest, db: DbSession, _user: CurrentUser) -> None:
    auth_service.logout(db, body.refresh_token)


# ---------------------------------------------------------------- Яндекс ID


@router.get("/providers", response_model=AuthProviders)
def providers() -> AuthProviders:
    """Какие способы входа включены на сервере — приложение показывает только их кнопки."""
    return AuthProviders(**oauth.enabled_providers())


@router.get("/oauth/{provider}/start", include_in_schema=True, status_code=status.HTTP_302_FOUND)
def oauth_start(provider: str, db: DbSession) -> RedirectResponse:
    return RedirectResponse(oauth.start(db, provider), status_code=status.HTTP_302_FOUND)


@router.get("/oauth/{provider}/callback", response_class=HTMLResponse)
def oauth_callback(
    provider: str,
    db: DbSession,
    code: str | None = None,
    state: str | None = None,
    error: Annotated[str | None, Query()] = None,
) -> HTMLResponse:
    """Сюда браузер возвращается от Яндекса. Страница сразу открывает приложение."""
    app_url = get_settings().app_auth_redirect
    if error or not code or not state:
        target = app_url + "?" + urlencode({"error": "Вход отменён"})
    else:
        try:
            user = oauth.callback(db, provider, code=code, state=state)
            target = app_url + "?" + urlencode({"code": codes.issue_oauth_code(db, user.id)})
        except oauth.OAuthFailed as e:
            target = app_url + "?" + urlencode({"error": str(e)})
    return HTMLResponse(_return_page(target))


@router.post("/oauth/exchange", response_model=AuthResponse)
def oauth_exchange(body: OAuthExchangeRequest, db: DbSession) -> AuthResponse:
    from app.models import User

    user = db.get(User, codes.take_oauth_code(db, body.code))
    return AuthResponse(user=user, tokens=auth_service.issue_tokens(db, user))


def _return_page(target: str) -> str:
    """Браузеры не всегда сами переходят по ссылке приложения, поэтому есть и кнопка."""
    href = html.escape(target, quote=True)
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Протокол</title>
<style>body{{font-family:sans-serif;display:flex;min-height:90vh;align-items:center;justify-content:center;
background:#f6f7fb;margin:0}}a{{background:#4f46e5;color:#fff;padding:14px 22px;border-radius:12px;
text-decoration:none;font-size:17px}}</style></head>
<body><a id="go" href="{href}">Вернуться в приложение</a>
<script>location.replace(document.getElementById("go").href)</script></body></html>"""
