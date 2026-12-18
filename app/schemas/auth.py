from pydantic import EmailStr, Field

from app.schemas.common import ApiModel
from app.schemas.user import UserOut


class RegisterRequest(ApiModel):
    name: str = Field(min_length=1, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    # Две отдельные галочки: согласие на обработку данных (152-ФЗ) и пользовательское соглашение.
    consent_given: bool
    terms_accepted: bool


class LoginRequest(ApiModel):
    email: EmailStr
    password: str


class RefreshRequest(ApiModel):
    refresh_token: str


class TokenPair(ApiModel):
    access_token: str
    refresh_token: str
    expires_in_sec: int


class AuthResponse(ApiModel):
    user: UserOut
    tokens: TokenPair


class RegisterPending(ApiModel):
    """Ответ на регистрацию, когда нужно подтвердить почту кодом из письма."""

    verification_required: bool = True
    email: str


class EmailRequest(ApiModel):
    email: EmailStr


class VerifyEmailRequest(ApiModel):
    email: EmailStr
    code: str = Field(min_length=4, max_length=10)


class ResetPasswordRequest(ApiModel):
    email: EmailStr
    code: str = Field(min_length=4, max_length=10)
    new_password: str = Field(min_length=8, max_length=128)


class OAuthExchangeRequest(ApiModel):
    code: str = Field(min_length=10, max_length=200)


class AuthProviders(ApiModel):
    email: bool = True
    yandex: bool
