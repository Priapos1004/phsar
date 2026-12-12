"""Top-level pytest fixtures.

DB fixtures live here so non-router tests (services, daos) can use them too.
Router-specific fixtures (auth headers, client, etc.) stay in
tests/routers/conftest.py.
"""

import asyncio
import logging

import pytest
from sqlalchemy import delete, event
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core import maintenance
from app.core.config import settings
from app.core.db import DATABASE_URL, async_session_maker
from app.core.db import engine as global_engine
from app.models.job import Job
from tests import ON_DEV_DB

# `pytest.ini`'s DEBUG live log would otherwise render numba's compiler passes during every
# galaxy fit: hundreds of thousands of records, which cost CI tens of seconds.
logging.getLogger("numba").setLevel(logging.WARNING)


def pytest_configure(config):
    # Workers would share the dev database: fixed usernames would block each other's
    # inserts, and the backup tests' staging table and dedupe would collide.
    if ON_DEV_DB and config.getoption("numprocesses"):
        raise pytest.UsageError("PHSAR_TEST_DB=dev runs serially; drop -n.")


def pytest_collection_finish(session):
    # After collection rather than at session start, so a run selecting only `nodb` tests
    # builds no database. Under pytest-xdist only the workers collect: each builds its own.
    if ON_DEV_DB:
        return
    if all(item.get_closest_marker("nodb") for item in session.items):
        # Left reachable, the database the last full run built would answer a test marked
        # `nodb` by mistake with stale rows. Every engine refuses to connect instead.
        event.listen(Engine, "do_connect", _refuse_connection)
        return
    # Deferred: it loads the seeders and the embedding model.
    from tests import _database

    _database.build()


def _refuse_connection(*_):
    pytest.fail("this test reaches the database: drop its `nodb` mark")


@pytest.fixture(autouse=True)
def reset_maintenance_state():
    """Globals — a stray flag from one test would 503 every subsequent
    test in the run, so reset around every test by default. The reset is
    free when no test touched the flags."""
    maintenance.set_maintenance(False)
    maintenance.set_scheduled_at(None)
    yield
    maintenance.set_maintenance(False)
    maintenance.set_scheduled_at(None)


async def _drain_async_close() -> None:
    """asyncpg schedules `_call_connection_lost` via `call_soon` when
    `connection.close()` runs. The callback executes on the next loop
    iteration, but pytest-asyncio gives each test its own event loop
    and closes it as soon as the test coroutine returns — if dispose's
    deferred close-chain hasn't unwound by then, the transport's
    `__del__` fires `ResourceWarning: unclosed transport` and the trace
    "Event loop is closed" appears under teardown. A single `sleep(0)`
    yields to the loop long enough for the chain to complete."""
    await asyncio.sleep(0)


@pytest.fixture(autouse=True)
async def _reset_global_engine_pool():
    """Each pytest-asyncio test gets a fresh event loop; asyncpg refuses
    pooled connections bound to a different loop. Dispose before + after
    so the next test acquires fresh connections AND this test's
    connections close cleanly (see `_drain_async_close`). Autouse across
    the suite — dispose is cheap on an empty pool, so tests that don't
    touch the global engine pay no real cost."""
    await global_engine.dispose()
    yield
    await global_engine.dispose()
    await _drain_async_close()


@pytest.fixture
async def db_engine():
    engine = create_async_engine(DATABASE_URL, future=True)
    yield engine
    await engine.dispose()
    await _drain_async_close()


@pytest.fixture
def backup_dir(tmp_path, monkeypatch):
    """Point `BACKUP_DIR` at a per-test temp dir, so anything that shells out
    `pg_dump` writes there instead of the real backup directory.

    Lives here rather than per-file because test modules in more than one
    directory need it — the router-level compression test is the one that put
    it outside `tests/services/`.

    On the dev database it skips its test: most take it to dump the whole
    catalogue, seconds a time, and nothing in its data changes what a backup
    test checks."""
    if ON_DEV_DB:
        pytest.skip("dumps the whole database; the suite's own database runs it")
    monkeypatch.setattr(settings, "BACKUP_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
async def tracked_jobs():
    """Tests that insert Jobs via real commits (worker integration tests,
    backup audit tests) collect their ids here for explicit teardown —
    the rolled-back `db_session` doesn't reach committed rows."""
    ids: list[int] = []
    yield ids
    if ids:
        async with async_session_maker() as s:
            await s.execute(delete(Job).where(Job.id.in_(ids)))
            await s.commit()


@pytest.fixture
async def db_session(db_engine):
    """A session whose changes are rolled back at the end of the test.

    PostgreSQL sequences (auto-increment IDs) do NOT roll back, so production
    IDs accumulate gaps from test runs — that's OK; tests should never assert
    on specific PK values.
    """
    async with db_engine.connect() as conn:
        trans = await conn.begin()
        async_session = async_sessionmaker(bind=conn, expire_on_commit=False)
        try:
            async with async_session() as session:
                yield session
        finally:
            await trans.rollback()
