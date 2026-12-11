from sqlalchemy import text

from app.core.db import engine


async def test_a_pooled_connection_the_database_dropped_is_replaced(db_session):
    async with engine.connect() as conn:
        pid = (await conn.execute(text("SELECT pg_backend_pid()"))).scalar_one()
    # As a database restart does to every pooled connection; waits until the backend is gone.
    await db_session.execute(text("SELECT pg_terminate_backend(:pid, 5000)"), {"pid": pid})

    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT 1"))).scalar_one() == 1
