import asyncio
import logging
import threading
import time
from datetime import timedelta

import jwt
import pytest
from argon2 import PasswordHasher

from app.core.config import settings
from app.core.security import (
    SESSION_MAX_AGE,
    create_access_token,
    needs_rehash,
    verify_password,
)
from app.daos.user_dao import UserDAO
from app.models.users import RoleType
from app.services import auth_service
from app.services.auth_service import create_user

logger = logging.getLogger(__name__)


def _decode(token_value: str) -> dict:
    return jwt.decode(token_value, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])


def _logged_in(ago: timedelta = timedelta(0)) -> dict:
    """The claim of a login that long ago, so a refresh is judged on the test's own subject."""
    return {"auth_time": int(time.time() - ago.total_seconds())}

# Constants for test users
TEST_USERNAME = "testuser1"
TEST_PASSWORD = "testpassword1"
TEST_INVALID_TOKEN = "thisisnotavalidtoken"

# Helper for logging in users (DRY)
async def login_user(client, username, password):
    return await client.post(
        "/auth/login",
        data={"username": username, "password": password},
        headers={"Content-Type": "application/x-www-form-urlencoded"}
    )

@pytest.mark.asyncio
async def test_register_and_login_flow(client, create_user_with_role):
    # Use generic role-based fixture
    await create_user_with_role(username=TEST_USERNAME, password=TEST_PASSWORD, role=RoleType.User)

    # Login as the new user
    login_resp = await login_user(client, TEST_USERNAME, TEST_PASSWORD)
    assert login_resp.status_code == 200
    logger.debug(f"Login token: {login_resp.json()}")

@pytest.mark.asyncio
async def test_register_with_invalid_token(client):
    reg_resp = await client.post("/auth/register", json={
        "username": "invaliduser",
        "password": "invalidpassword",
        "registration_token": TEST_INVALID_TOKEN
    })
    assert reg_resp.status_code == 400
    logger.debug(f"Invalid token register response: {reg_resp.json()}")

@pytest.mark.asyncio
async def test_register_with_used_token(client, create_user_with_role, get_admin_token):
    admin_token = await get_admin_token()

    # Issue a registration token via admin endpoint
    issue_resp = await client.post(
        "/admin/registration-tokens",
        json={"role": RoleType.User.value},
        headers={"Authorization": f"Bearer {admin_token}"}
    )
    reg_token = issue_resp.json()["token"]

    # Register first time
    reg_resp_1 = await client.post("/auth/register", json={
        "username": "firstuse",
        "password": "firstpass",
        "registration_token": reg_token
    })
    assert reg_resp_1.status_code == 200

    # Attempt second registration with same token
    reg_resp_2 = await client.post("/auth/register", json={
        "username": "seconduse",
        "password": "secondpass",
        "registration_token": reg_token
    })
    assert reg_resp_2.status_code == 400
    logger.debug(f"Re-used token register response: {reg_resp_2.json()}")

@pytest.mark.asyncio
async def test_login_with_wrong_password(client, create_user_with_role):
    # Create a normal user
    await create_user_with_role(username="wrongpassuser", password="correctpass", role=RoleType.User)

    # Attempt login with wrong password
    login_resp = await login_user(client, "wrongpassuser", "wrongpass")
    assert login_resp.status_code == 401
    logger.debug(f"Wrong password login response: {login_resp.json()}")

# Written by passlib's argon2 handler, the format every stored hash of an existing account is in.
PASSLIB_HASH = "$argon2id$v=19$m=65536,t=3,p=4$4BzjXIuxttaa815rTUlJ6Q$Br+I1by5fH+RtLWqeJTQQ6Qy9RiAj6R/6seATCD4kII"
PASSLIB_PASSWORD = "a passlib-era password"


async def test_a_passlib_hash_still_signs_in(client, db_session):
    await create_user(db_session, "passlibuser", PASSLIB_HASH, RoleType.User)

    assert (await login_user(client, "passlibuser", PASSLIB_PASSWORD)).status_code == 200
    assert (await login_user(client, "passlibuser", "not it")).status_code == 401


async def test_a_hash_under_weaker_parameters_is_rewritten_at_login(client, db_session):
    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash("weakpass")
    await create_user(db_session, "weakhashuser", weak, RoleType.User)

    assert (await login_user(client, "weakhashuser", "weakpass")).status_code == 200
    user = await UserDAO().get_by_username(db_session, "weakhashuser")
    assert user is not None
    stored = user.hashed_password
    assert stored != weak
    assert verify_password("weakpass", stored)
    assert not needs_rehash(stored)


async def test_a_stored_hash_argon2_cannot_read_refuses_rather_than_errors(client, db_session):
    await create_user(db_session, "badhashuser", "not-an-argon2-hash", RoleType.User)

    assert (await login_user(client, "badhashuser", "anything")).status_code == 401


async def test_a_login_verifies_off_the_event_loop(client, make_auth_user, monkeypatch):
    await make_auth_user(TEST_USERNAME, TEST_PASSWORD, RoleType.User)
    loop_thread, threads = threading.current_thread(), []

    def verify(password: str, hashed: str) -> bool:
        threads.append(threading.current_thread())
        return verify_password(password, hashed)

    monkeypatch.setattr(auth_service, "verify_password", verify)
    assert (await login_user(client, TEST_USERNAME, TEST_PASSWORD)).status_code == 200
    assert threads and loop_thread not in threads


async def test_hashes_run_one_at_a_time(monkeypatch):
    running, most = 0, 0
    guard = threading.Lock()

    def hash_slowly(password: str) -> str:
        nonlocal running, most
        with guard:
            running += 1
            most = max(most, running)
        time.sleep(0.02)
        with guard:
            running -= 1
        return password

    monkeypatch.setattr(auth_service, "get_password_hash", hash_slowly)
    await asyncio.gather(auth_service._hash_password("a"), auth_service._hash_password("b"))
    assert most == 1

@pytest.mark.asyncio
async def test_validate_with_valid_token(client, create_user_with_role):
    # Create and login a user
    await create_user_with_role(username=TEST_USERNAME, password=TEST_PASSWORD, role=RoleType.User)

    login_resp = await login_user(client, TEST_USERNAME, TEST_PASSWORD)
    assert login_resp.status_code == 200
    token_value = login_resp.json()["access_token"]

    # Validate token
    validate_resp = await client.get(
        "/auth/validate",
        headers={"Authorization": f"Bearer {token_value}"}
    )
    assert validate_resp.status_code == 200
    data = validate_resp.json()
    assert data.get("is_valid") is True
    logger.debug(f"Validate with valid token response: {data}")

@pytest.mark.asyncio
async def test_validate_without_token(client):
    # Call validate with no token
    validate_resp = await client.get("/auth/validate")
    assert validate_resp.status_code == 401
    logger.debug(f"Validate without token response: {validate_resp.json()}")

@pytest.mark.asyncio
async def test_validate_with_invalid_token(client):
    # Call validate with an invalid token
    validate_resp = await client.get(
        "/auth/validate",
        headers={"Authorization": f"Bearer {TEST_INVALID_TOKEN}"}
    )
    assert validate_resp.status_code == 401
    logger.debug(f"Validate with invalid token response: {validate_resp.json()}")


@pytest.mark.asyncio
async def test_refresh_extends_expiry_but_not_the_session_start(client, create_user_with_role):
    # The user must exist for get_current_user's DB lookup; we then craft a
    # short-lived (but still valid) token for them so the new full-lifetime
    # token has an unambiguously later exp — proving the sliding re-issue. Its
    # login an hour back tells a carried-over auth_time from a restarted one.
    await create_user_with_role(username=TEST_USERNAME, password=TEST_PASSWORD, role=RoleType.User)
    short_token = create_access_token(
        data={"sub": TEST_USERNAME, "role": RoleType.User.value, **_logged_in(timedelta(hours=1))},
        expires_delta=timedelta(minutes=1),
    )

    refresh_resp = await client.post(
        "/auth/refresh",
        headers={"Authorization": f"Bearer {short_token}"},
    )
    assert refresh_resp.status_code == 200
    old, new = _decode(short_token), _decode(refresh_resp.json()["access_token"])
    assert new["exp"] > old["exp"]
    assert new["auth_time"] == old["auth_time"]


@pytest.mark.parametrize(
    ("login_ago", "refreshes"),
    [
        (SESSION_MAX_AGE - timedelta(minutes=5), 200),
        (SESSION_MAX_AGE, 401),
        (None, 401),
    ],
    ids=["inside the cap", "past the cap", "no login time"],
)
async def test_the_session_cap_stops_the_refresh_alone(client, make_auth_user, login_ago, refreshes):
    await make_auth_user(TEST_USERNAME, TEST_PASSWORD, RoleType.User)
    claims = {} if login_ago is None else _logged_in(login_ago)
    token = create_access_token(data={"sub": TEST_USERNAME, "role": RoleType.User.value, **claims})
    headers = {"Authorization": f"Bearer {token}"}

    assert (await client.get("/auth/validate", headers=headers)).status_code == 200
    assert (await client.post("/auth/refresh", headers=headers)).status_code == refreshes


@pytest.mark.asyncio
async def test_refresh_preserves_sub_and_role(client, create_user_with_role):
    await create_user_with_role(username=TEST_USERNAME, password=TEST_PASSWORD, role=RoleType.User)
    login_token = (await login_user(client, TEST_USERNAME, TEST_PASSWORD)).json()["access_token"]

    refresh_resp = await client.post(
        "/auth/refresh",
        headers={"Authorization": f"Bearer {login_token}"},
    )
    assert refresh_resp.status_code == 200
    payload = _decode(refresh_resp.json()["access_token"])
    assert payload["sub"] == TEST_USERNAME
    assert payload["role"] == RoleType.User.value


@pytest.mark.asyncio
async def test_restricted_user_can_refresh(client, create_user_with_role):
    # Refresh must NOT be role-gated — guests keep their session alive too.
    restricted_token = await create_user_with_role(
        username="refreshguest", password="guestpass1", role=RoleType.RestrictedUser
    )
    refresh_resp = await client.post(
        "/auth/refresh",
        headers={"Authorization": f"Bearer {restricted_token}"},
    )
    assert refresh_resp.status_code == 200
    assert _decode(refresh_resp.json()["access_token"])["role"] == RoleType.RestrictedUser.value


@pytest.mark.asyncio
async def test_refresh_without_token(client):
    refresh_resp = await client.post("/auth/refresh")
    assert refresh_resp.status_code == 401


@pytest.mark.asyncio
async def test_refresh_with_invalid_token(client):
    refresh_resp = await client.post(
        "/auth/refresh",
        headers={"Authorization": f"Bearer {TEST_INVALID_TOKEN}"},
    )
    assert refresh_resp.status_code == 401


@pytest.mark.asyncio
async def test_refresh_with_expired_token(client, create_user_with_role):
    # Can't refresh a dead token — get_current_user 401s on the expired exp
    # before any DB lookup, so an idle session that lapsed stays logged out.
    await create_user_with_role(username=TEST_USERNAME, password=TEST_PASSWORD, role=RoleType.User)
    expired_token = create_access_token(
        data={"sub": TEST_USERNAME, "role": RoleType.User.value, **_logged_in()},
        expires_delta=timedelta(seconds=-1),
    )
    refresh_resp = await client.post(
        "/auth/refresh",
        headers={"Authorization": f"Bearer {expired_token}"},
    )
    assert refresh_resp.status_code == 401


@pytest.mark.asyncio
async def test_validly_signed_token_without_sub_is_rejected(client):
    # Signed with the real key, so only the claim check stands between it and a
    # user lookup on a missing username.
    token = create_access_token(data={"role": RoleType.User.value, **_logged_in()})
    refresh_resp = await client.post(
        "/auth/refresh",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert refresh_resp.status_code == 401
