from pydantic import EmailStr, Field

from app.schemas.common import ApiModel
from app.schemas.user import UserOut


class RegisterRequest(ApiModel):
    name: str = Field(min_length=1, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    consent_given: bool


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
