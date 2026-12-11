import logging

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

logger = logging.getLogger(__name__)

_BEHIND = text(
    "SELECT name, installed_version, default_version, format('ALTER EXTENSION %I UPDATE', name)"
    " FROM pg_available_extensions WHERE installed_version <> default_version"
)


async def update_extensions(conn: AsyncConnection) -> None:
    """Bring each installed extension up to the version its library ships.

    A new library (a pgvector bump in phsar/db, a PostgreSQL major's contrib) leaves the
    extension's SQL objects where they were until `ALTER EXTENSION ... UPDATE` runs in that
    database, and until then whatever the new version added is missing, without an error.
    Once current it finds nothing to do.

    Each update runs in a savepoint, so one that fails is logged and skipped. The case is a
    rollback to an older image: the extension is then ahead of its library, which has no
    path back down, and the backend has to start anyway for the backup restore that follows."""
    for name, installed, default, statement in (await conn.execute(_BEHIND)).all():
        try:
            async with conn.begin_nested():
                await conn.execute(text(statement))
        except DBAPIError as exc:
            logger.warning("Could not update extension %s from %s: %s", name, installed, exc.orig)
        else:
            logger.info("Updated extension %s from %s to %s", name, installed, default)
