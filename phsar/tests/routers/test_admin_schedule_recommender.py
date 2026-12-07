"""POST /admin/jobs/schedule-recommender — the cron-token-gated recommender refresh on its own.

schedule-nightly queues the same job; this endpoint is for ad-hoc triggers.
"""

from datetime import datetime, timezone

from sqlalchemy import delete, select

from app.core import maintenance
from app.models.job import Job, JobKind
from tests.routers.conftest import CRON_AUTH_HEADER as GOOD_HEADER

URL = "/admin/jobs/schedule-recommender"


async def test_schedule_recommender_requires_cron_token(cron_client):
    resp = await cron_client.post(URL)
    assert resp.status_code == 401


async def test_schedule_recommender_rejects_wrong_token(cron_client):
    resp = await cron_client.post(URL, headers={"Authorization": "Bearer nope"})
    assert resp.status_code == 401


async def test_schedule_recommender_enqueues_one_refresh(cron_client, db_session):
    """Once: a second call while it waits is a 409."""
    await db_session.execute(delete(Job).where(Job.kind == JobKind.recommender_refresh))
    before = datetime.now(timezone.utc)
    resp = await cron_client.post(f"{URL}?delay_minutes=20", headers=GOOD_HEADER)
    assert resp.status_code == 200, resp.text

    body = resp.json()
    job = (await db_session.execute(select(Job).where(Job.uuid == body["job_uuid"]))).scalars().one()
    assert job.kind is JobKind.recommender_refresh
    delta = (datetime.fromisoformat(body["scheduled_at"]) - before).total_seconds()
    assert 19 * 60 <= delta <= 21 * 60
    assert job.not_before_at == datetime.fromisoformat(body["scheduled_at"])

    again = await cron_client.post(f"{URL}?delay_minutes=20", headers=GOOD_HEADER)
    assert again.status_code == 409


async def test_schedule_recommender_runs_at_once_by_default(cron_client, db_session):
    """No banner counts down to a refresh, so it waits for nothing unless asked."""
    await db_session.execute(delete(Job).where(Job.kind == JobKind.recommender_refresh))
    before = datetime.now(timezone.utc)
    resp = await cron_client.post(URL, headers=GOOD_HEADER)
    assert resp.status_code == 200, resp.text
    assert (datetime.fromisoformat(resp.json()["scheduled_at"]) - before).total_seconds() < 60


async def test_schedule_recommender_rejects_out_of_range_delay(cron_client):
    for bad in (-1, 1441):
        resp = await cron_client.post(f"{URL}?delay_minutes={bad}", headers=GOOD_HEADER)
        assert resp.status_code == 422, f"delay_minutes={bad} should be rejected"


async def test_schedule_recommender_allowlisted_during_maintenance(cron_client, db_session):
    """A cron call landing mid-sweep still queues the refresh instead of 503ing."""
    await db_session.execute(delete(Job).where(Job.kind == JobKind.recommender_refresh))
    maintenance.set_maintenance(True)
    try:
        resp = await cron_client.post(f"{URL}?delay_minutes=5", headers=GOOD_HEADER)
    finally:
        maintenance.set_maintenance(False)
    assert resp.status_code == 200, resp.text
