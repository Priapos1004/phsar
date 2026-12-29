# app/core/security.py
import time
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import settings
from app.models.users import RoleType

# Argon2id with argon2-cffi's defaults (RFC 9106's low-memory profile). Raising them needs no
# migration: `needs_rehash` then flags every older hash, and the next login rewrites it. At
# these settings a hash is about 100 ms of CPU and 64 MiB, its lanes on parallel threads.
_hasher = PasswordHasher()

# How long after its login a session can still be refreshed, so it ends at most one token
# lifetime later. It bounds a stolen token, which could otherwise be refreshed forever.
SESSION_MAX_AGE = timedelta(hours=6)

def verify_password(plain_password: str, hashed_password: str) -> bool:
    """False for a wrong password and for a stored hash argon2 cannot read, so neither 500s."""
    try:
        return _hasher.verify(hashed_password, plain_password)
    except (VerificationError, InvalidHashError):
        return False

def get_password_hash(password: str) -> str:
    return _hasher.hash(password)

# One fixed dummy hash to equalize timing when user doesn't exist
DUMMY_HASH = get_password_hash("not-the-right-password")

def needs_rehash(hashed_password: str) -> bool:
    return _hasher.check_needs_rehash(hashed_password)

def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    if expires_delta:
        expire = datetime.now(UTC) + expires_delta
    else:
        expire = datetime.now(UTC) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    return jwt.encode({**data, "exp": expire}, settings.SECRET_KEY, algorithm=settings.ALGORITHM)

def create_user_access_token(username: str, role: RoleType, auth_time: int | None = None) -> str:
    """The access token every auth route hands a user, so its claims live in one place.

    `auth_time` is when the user logged in. A refresh must pass the old token's: omitting it
    starts a new session, which would lift the cap."""
    return create_access_token({
        "sub": username,
        "role": role.value,
        "auth_time": int(time.time()) if auth_time is None else auth_time,
    })
