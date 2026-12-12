import logging
from unittest.mock import AsyncMock

import pytest
from alembic.command import current
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core import db_extensions
from tests._database import alembic_config


async def _scalar(db, sql: str):
    return (await db.execute(text(sql))).scalar_one()


async def test_an_extension_behind_its_library_is_updated(db_session):
    # pg_trgm's oldest install script is 1.3, behind the version its library ships. The
    # drop and the recreate sit in the test's transaction, which rolls them back.
    await db_session.execute(text("DROP EXTENSION pg_trgm CASCADE"))
    await db_session.execute(text("CREATE EXTENSION pg_trgm VERSION '1.3'"))
    default = await _scalar(
        db_session, "SELECT default_version FROM pg_available_extensions WHERE name = 'pg_trgm'"
    )
    assert default != "1.3"

    await db_extensions.update_extensions(await db_session.connection())

    assert await _scalar(
        db_session, "SELECT extversion FROM pg_extension WHERE extname = 'pg_trgm'"
    ) == default


async def test_a_version_the_library_only_updates_from_counts_as_known(db_session):
    # pg_trgm 1.1 has update scripts but no install script, as an older pgvector has under a
    # newer library. The catalog edit stands in for an old database and is rolled back.
    await db_session.execute(text("UPDATE pg_extension SET extversion = '1.1' WHERE extname = 'pg_trgm'"))

    rows = (await db_session.execute(db_extensions._NOT_AT_DEFAULT)).all()

    assert [row.known for row in rows if row.name == "pg_trgm"] == [True]


async def test_an_extension_ahead_of_its_library_is_logged_and_left(db_session, caplog):
    # Where a rollback to an older image leaves it; an update from there would raise.
    await db_session.execute(text("UPDATE pg_extension SET extversion = '99.0' WHERE extname = 'pg_trgm'"))

    with caplog.at_level(logging.WARNING, logger=db_extensions.__name__):
        await db_extensions.update_extensions(await db_session.connection())

    assert "Extension pg_trgm is at 99.0" in caplog.text


async def test_any_other_failed_update_raises(db_session, monkeypatch):
    monkeypatch.setattr(
        db_extensions,
        "_NOT_AT_DEFAULT",
        text("SELECT 'missing', '1.0', '2.0', 'ALTER EXTENSION missing UPDATE', true"),
    )

    with pytest.raises(DBAPIError):
        await db_extensions.update_extensions(await db_session.connection())


def test_every_migration_run_brings_the_extensions_up(monkeypatch):
    # alembic executes env.py afresh on each command, so its import picks up the spy. Sync,
    # because env.py starts its own event loop.
    spy = AsyncMock()
    monkeypatch.setattr(db_extensions, "update_extensions", spy)
    current(alembic_config())

    spy.assert_awaited_once()
