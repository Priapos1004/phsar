import logging
import secrets
from datetime import UTC, datetime, timedelta

import anyio
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    DUMMY_HASH,
    get_password_hash,
    needs_rehash,
    verify_password,
)
from app.daos.recommendation_dao import RecommendationDAO
from app.daos.registration_token_dao import RegistrationTokenDAO
from app.daos.user_dao import UserDAO
from app.exceptions import (
    InvalidPasswordError,
    InvalidRegistrationTokenError,
    RegistrationTokenAlreadyUsedError,
    RegistrationTokenExpiredError,
    UserAlreadyExistsError,
)
from app.models.registration_token import RegistrationToken
from app.models.users import RoleType, Users
from app.schemas.auth_schema import UserCreateWithToken
from app.services import tag_service, user_settings_service
from app.services.spoiler_service import recompute_visibility

logger = logging.getLogger(__name__)

user_dao = UserDAO()
registration_token_dao = RegistrationTokenDAO()
recommendation_dao = RecommendationDAO()

# A hash (its cost is on security.py's `_hasher`) stalls every other request when run on
# the event loop, and stacks its memory per thread when run uncapped. One at a time in a
# thread queues a burst instead: a hash already runs more lanes than the VM has cores, so a
# second at once would only compete for the same cores.
_hashing = anyio.CapacityLimiter(1)


async def _hash_password(password: str) -> str:
    return await anyio.to_thread.run_sync(get_password_hash, password, limiter=_hashing)


async def _verify_password(password: str, hashed_password: str) -> bool:
    return await anyio.to_thread.run_sync(verify_password, password, hashed_password, limiter=_hashing)


async def create_user(db: AsyncSession, username: str, hashed_password: str, role: RoleType) -> Users:
    """A user with every per-user default. Every user the app creates comes from here, and the
    router test fixtures' too, so a default added later reaches each. Does not commit."""
    user = Users(username=username, hashed_password=hashed_password, role=role)
    await user_dao.create(db, user)
    await user_settings_service.create_default_settings(db, user.id)
    # Restricted users are pinned to spoiler=off and never read the cache, so skip building
    # one. They also can't write watchlists, so they get no default tag.
    if role != RoleType.RestrictedUser:
        await recompute_visibility(db, user.id, None)
        await tag_service.create_default_tag(db, user.id)
    return user


async def register(user_data: UserCreateWithToken, db: AsyncSession):
    existing_user = await user_dao.get_by_username(db, user_data.username)
    if existing_user:
        raise UserAlreadyExistsError(user_data.username)

    token_obj = await registration_token_dao.get_by_token(db, user_data.registration_token)
    if not token_obj:
        raise InvalidRegistrationTokenError()
    # Check used_at (not the FK) because the FK is SET NULL on user deletion
    if token_obj.used_at is not None:
        raise RegistrationTokenAlreadyUsedError()
    if token_obj.is_expired:
        raise RegistrationTokenExpiredError()

    new_user = await create_user(db, user_data.username, await _hash_password(user_data.password), token_obj.role)
    token_obj.was_used_for_user_id = new_user.id
    token_obj.used_at = datetime.now(UTC)

    await db.commit()
    await db.refresh(new_user)
    return new_user


async def authenticate(username: str, password: str, db: AsyncSession):
    user = await user_dao.get_by_username(db, username)

    hash_to_check = user.hashed_password if user else DUMMY_HASH
    ok = await _verify_password(password, hash_to_check)

    if (not ok) or (user is None):
        return None

    if needs_rehash(user.hashed_password):
        new_hash = await _hash_password(password)
        try:
            updated = await user_dao.update_password_hash(
                db, user.id, user.hashed_password, new_hash
            )
            if updated:
                user.hashed_password = new_hash
                logger.info("Password hash rehashed for user_name=%s", user.username)
            await db.commit()
        except SQLAlchemyError:
            await db.rollback()
            # Log the in-scope `username` parameter, not `user.username`:
            # the rollback expires `user`. See scrape_dispatcher
            # `_try_step1_refresh` for the post-rollback expiry rationale.
            logger.exception("Failed to rehash password for user_name=%s", username)
            user = await user_dao.get_by_username(db, username)

    return user


async def delete_account(user: Users, password: str, db: AsyncSession) -> None:
    """Delete user account after verifying password. The ORM and DB cascades take the related data."""
    if not await _verify_password(password, user.hashed_password):
        raise InvalidPasswordError()
    # The delete reaches the ratings before the user, the reverse of a save's order: without the
    # lock first, the two deadlock.
    await user_dao.lock(db, user.id)
    # The same for a recompute of the ranking, which holds this row while it inserts rows naming the user.
    await recommendation_dao.lock(db, user.id)
    await user_dao.delete(db, user)
    await db.commit()


async def create_registration_token(
    role: RoleType, created_by_user: Users, db: AsyncSession, expires_in_days: int = 7
):
    token_str = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    new_token = RegistrationToken(
        token=token_str,
        created_by_user_id=created_by_user.id,
        role=role,
        expires_on=now + timedelta(days=expires_in_days),
    )
    await registration_token_dao.create(db, new_token)
    await db.commit()
    await db.refresh(new_token)
    return new_token
