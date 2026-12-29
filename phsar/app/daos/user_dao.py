from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.daos.base_dao import BaseDAO, rows_affected
from app.exceptions import CouldNotValidateCredentialsError
from app.models.users import RoleType, Users


class UserDAO(BaseDAO[Users]):
    def __init__(self):
        super().__init__(Users)

    async def get_by_username(self, db: AsyncSession, username: str) -> Users | None:
        return await self.get_by_field(db, username=username)

    async def lock(self, db: AsyncSession, user_id: int) -> None:
        """Queue with the user's other writes that take this lock, until the caller commits
        (rules/backend.md, "A user's writes queue").

        `key_share` weakens the lock to `FOR NO KEY UPDATE`: the plain one would also block every
        insert whose foreign key names the user, such as the recommender's.

        Raises when the user is gone: their account's deletion can commit while this waits, and
        what the caller then wrote would name nobody."""
        user = await db.scalar(select(Users.id).where(Users.id == user_id).with_for_update(key_share=True))
        if user is None:
            raise CouldNotValidateCredentialsError()

    async def count_non_restricted(self, db: AsyncSession) -> int:
        """Users eligible for watchlists/custom lists (admin Overview aggregate).
        Restricted (guest) users are barred from the tag system, so they're the
        wrong denominator for a list-adoption average."""
        result = await db.execute(
            select(func.count()).select_from(Users).where(Users.role != RoleType.RestrictedUser)
        )
        return result.scalar_one()

    async def update_password_hash(
        self, db: AsyncSession, user_id: int, old_hash: str, new_hash: str
    ) -> bool:
        """Conditionally update password hash (race-safe). Returns True if updated."""
        stmt = (
            update(Users)
            .where(Users.id == user_id, Users.hashed_password == old_hash)
            .values(hashed_password=new_hash)
        )
        result = await db.execute(stmt)
        return rows_affected(result) == 1
