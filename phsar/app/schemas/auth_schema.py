from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field

from app.models.users import RoleType
from app.schemas.common_schema import DbText

# Bounds what gets hashed. Past `UserCreate`'s maximum, because a password set in the env never went
# through it.
PasswordAttempt = Annotated[DbText, Field(max_length=1000)]


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_-]+$")
    password: DbText = Field(min_length=8, max_length=128)

class UserCreateWithToken(UserCreate):
    registration_token: DbText = Field(max_length=100)

class UserLogin(BaseModel):
    username: DbText = Field(max_length=200)
    password: PasswordAttempt

class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"

class TokenPayload(BaseModel):
    token: str

class TokenValidationResponse(BaseModel):
    is_valid: bool

class RegistrationTokenResponse(BaseModel):
    token: str
    role: RoleType
    created_by: str
    expires_on: datetime


class DeleteAccountRequest(BaseModel):
    password: PasswordAttempt
