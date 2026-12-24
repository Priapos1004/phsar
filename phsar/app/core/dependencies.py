import secrets
import time
from collections.abc import AsyncGenerator
from typing import Any

import jwt
from fastapi import Depends, Header
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import async_session_maker
from app.core.security import SESSION_MAX_AGE, decompress_and_decode
from app.daos.user_dao import UserDAO
from app.exceptions import (
    CouldNotValidateCredentialsError,
    InsufficientPermissionsError,
    InvalidCronTokenError,
    MalformedTokenError,
    MissingSearchDataError,
    PhsarBaseError,
    TokenVersionMismatchError,
)
from app.models.users import RoleType, Users

user_dao = UserDAO()

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")

async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_maker() as session:
        yield session

async def get_token_claims(token: str = Depends(oauth2_scheme)) -> dict[str, Any]:
    try:
        # PyJWT rejects a non-string sub on its own; `require` adds the missing one.
        return jwt.decode(
            token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM], options={"require": ["sub"]}
        )
    except jwt.InvalidTokenError:
        raise CouldNotValidateCredentialsError() from None

async def get_current_user(
    db: AsyncSession = Depends(get_db), claims: dict[str, Any] = Depends(get_token_claims)
) -> Users:
    user = await user_dao.get_by_username(db, claims["sub"])
    if user is None:
        raise CouldNotValidateCredentialsError()
    return user

async def get_session_start(claims: dict[str, Any] = Depends(get_token_claims)) -> int:
    """The token's login time, refused once the session is past `SESSION_MAX_AGE`; a token
    without one counts as past it.

    Checked at the refresh rather than clamped into `exp`: near a clamped `exp` every refresh
    hands back the same expiry, so an active tab would refresh on each tick."""
    auth_time = claims.get("auth_time", 0)
    if time.time() - auth_time >= SESSION_MAX_AGE.total_seconds():
        raise CouldNotValidateCredentialsError()
    return auth_time

def require_roles(allowed_roles: RoleType | list[RoleType]):
    if isinstance(allowed_roles, RoleType):
        allowed_roles = [allowed_roles]

    async def role_checker(current_user = Depends(get_current_user)):
        if current_user.role not in allowed_roles:
            raise InsufficientPermissionsError()
        return current_user

    return role_checker


# Shared role dependency: User and Admin (excludes RestrictedUser)
require_user_or_admin = require_roles([RoleType.User, RoleType.Admin])


def require_bearer_token(expected_token: str, error_factory: type[PhsarBaseError]):
    """Builds a FastAPI dependency that enforces a shared bearer token.

    Fails closed when the configured token is empty so an unset secret can't be
    brute-forced. Uses secrets.compare_digest for timing-safe comparison.
    """
    def _dep(authorization: str | None = Header(default=None)) -> None:
        if not expected_token:
            raise error_factory()
        if not authorization or not authorization.startswith("Bearer "):
            raise error_factory()
        provided = authorization.removeprefix("Bearer ").strip()
        if not secrets.compare_digest(provided, expected_token):
            raise error_factory()
    return _dep


# Bind once at module load. Do NOT call require_bearer_token inline inside
# Depends(...) — that would create a fresh function per request and defeat
# FastAPI's identity-based dependency caching.
require_jobs_cron_token = require_bearer_token(settings.JOBS_CRON_TOKEN, InvalidCronTokenError)


def verify_url_token(token: str) -> dict:
    try:
        # Decode and verify JWT signature
        payload = jwt.decode(
            token,
            settings.SEARCH_SECRET_KEY,
            algorithms=[settings.ALGORITHM],
            # Every issued token carries ver, so one without it is malformed
            # rather than a version mismatch.
            options={"require": ["ver"]},
        )

        # Check API version
        payload_version = payload["ver"]
        if payload_version != settings.CURRENT_SEARCH_API_VERSION:
            raise TokenVersionMismatchError(payload_version)

        # Extract and decompress search data
        compressed_data = payload.get("data")
        if not compressed_data:
            raise MissingSearchDataError()

        return decompress_and_decode(compressed_data)

    except jwt.InvalidTokenError:
        raise MalformedTokenError() from None
