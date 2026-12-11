import logging
from unittest.mock import AsyncMock

from alembic.command import current
from sqlalchemy import text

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


async def test_an_update_that_fails_is_logged_and_the_transaction_carries_on(
    db_session, monkeypatch, caplog
):
    monkeypatch.setattr(
        db_extensions,
        "_BEHIND",
        text("SELECT 'missing', '1.0', '2.0', 'ALTER EXTENSION missing UPDATE'"),
    )

    with caplog.at_level(logging.WARNING, logger=db_extensions.__name__):
        await db_extensions.update_extensions(await db_session.connection())

    assert "Could not update extension missing from 1.0" in caplog.text
    assert await _scalar(db_session, "SELECT 1") == 1


def test_every_migration_run_brings_the_extensions_up(monkeypatch):
    # alembic executes env.py afresh on each command, so its import picks up the spy. Sync,
    # because env.py starts its own event loop.
    spy = AsyncMock()
    monkeypatch.setattr(db_extensions, "update_extensions", spy)
    current(alembic_config())

    spy.assert_awaited_once()
