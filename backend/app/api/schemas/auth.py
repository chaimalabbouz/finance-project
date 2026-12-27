from __future__ import annotations

from typing import Annotated

from pydantic import AfterValidator, BaseModel, EmailStr

from .common import ShortText, UtcDatetime, limited_text

Email = Annotated[EmailStr, AfterValidator(str.lower)]
Password = limited_text(128, minimum=12, strip=False)


class LoginRequest(BaseModel):
    email: Email
    password: Password


class RegisterRequest(LoginRequest):
    display_name: ShortText


class UserOut(BaseModel):
    id: str
    email: str
    display_name: str


class SessionOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class QuotaOut(BaseModel):
    limit: int
    used: int
    remaining: int
    resets_at: UtcDatetime


class MeOut(BaseModel):
    user: UserOut | None
    quota: QuotaOut
