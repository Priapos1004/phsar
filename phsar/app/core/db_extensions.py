import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

logger = logging.getLogger(__name__)

# `known`: whether the installed version appears in the library's scripts. Read from the update
# paths, not pg_available_extension_versions, which lists only what installs fresh: pgvector
# ships an install script for its newest version alone, and update scripts up from the older ones.
_NOT_AT_DEFAULT = text(
    "SELECT a.name, a.installed_version, a.default_version,"
    " format('ALTER EXTENSION %I UPDATE', a.name),"
    " EXISTS (SELECT 1 FROM pg_extension_update_paths(a.name) p"
    " WHERE p.source = a.installed_version) AS known"
    " FROM pg_available_extensions a WHERE a.installed_version <> a.default_version"
)


async def update_extensions(conn: AsyncConnection) -> None:
    """Bring each installed extension up to the version its library ships.

    A new library (a pgvector bump in phsar/db, a PostgreSQL major's contrib) leaves the
    extension's SQL objects where they were until `ALTER EXTENSION ... UPDATE` runs in that
    database, and until then whatever the new version added is missing, without an error.
    Once current it finds nothing to do.

    An extension at a version its library does not know is logged and left: a rollback to an
    older image puts it ahead of its library, and the backend still has to start for the
    restore that follows. Any other failure raises, a known version without a path to the
    default among them, and fails the migration run as a failed migration would."""
    for name, installed, default, statement, known in (await conn.execute(_NOT_AT_DEFAULT)).all():
        if not known:
            logger.warning("Extension %s is at %s, which its library (%s) does not know", name, installed, default)
            continue
        await conn.execute(text(statement))
        logger.info("Updated extension %s from %s to %s", name, installed, default)
