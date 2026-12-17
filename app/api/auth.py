from fastapi import APIRouter, status

from app.api.deps import CurrentUser, DbSession
from app.schemas.auth import AuthResponse, LoginRequest, RefreshRequest, RegisterRequest, TokenPair
from app.services import auth as auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def register(body: RegisterRequest, db: DbSession) -> AuthResponse:
    user = auth_service.register(
        db, name=body.name, email=body.email, password=body.password, consent_given=body.consent_given
    )
    return AuthResponse(user=user, tokens=auth_service.issue_tokens(db, user))


@router.post("/login", response_model=AuthResponse)
def login(body: LoginRequest, db: DbSession) -> AuthResponse:
    user = auth_service.login(db, email=body.email, password=body.password)
    return AuthResponse(user=user, tokens=auth_service.issue_tokens(db, user))


@router.post("/refresh", response_model=TokenPair)
def refresh(body: RefreshRequest, db: DbSession) -> TokenPair:
    return auth_service.refresh(db, body.refresh_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(body: RefreshRequest, db: DbSession, _user: CurrentUser) -> None:
    auth_service.logout(db, body.refresh_token)
