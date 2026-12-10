"""The `watch_events_log` trigger and its migration's backfill, against a real database.

A test runs in one transaction, so `now()` is the same for every write in it: an event is
made older by moving its `watched_at`, which is all the merge window and the order read."""

from datetime import timedelta

import pytest
from sqlalchemy import delete, func, select, text, update

from app.daos.user_dao import UserDAO
from app.daos.watch_event_dao import WatchEventDAO
from app.models.anime import Anime
from app.models.media import Media
from app.models.ratings import Ratings, WatchStatus
from app.models.watch_event import WatchEvent
from tests._database import migration_module
from tests._helpers import make_user, media_kwargs

ON_HOLD, DROPPED, COMPLETED = WatchStatus.on_hold, WatchStatus.dropped, WatchStatus.completed


@pytest.fixture
async def rated(db_session):
    """A user and one media, not rated yet."""
    user = await make_user(db_session, "watch-log-user")
    media = await _media(db_session, -92001)
    return db_session, user, media


async def _media(db, mal_id):
    anime = Anime(mal_id=mal_id, title=f"A{mal_id}-watch-log")
    db.add(anime)
    await db.flush()
    media = Media(**media_kwargs(anime.id, mal_id))
    db.add(media)
    await db.flush()
    return media


async def _rate(db, user, media, status, episodes=None):
    """Rate the media, or change its rating, as one SQL write the trigger sees."""
    where = (Ratings.user_id == user.id, Ratings.media_id == media.id)
    if await db.scalar(select(Ratings.id).where(*where)) is None:
        db.add(Ratings(user_id=user.id, media_id=media.id, rating=7.0, watch_status=status, episodes_watched=episodes))
        await db.flush()
    else:
        await db.execute(update(Ratings).where(*where).values(watch_status=status, episodes_watched=episodes))


def _events(user, media, *columns):
    return (
        select(*columns).where(WatchEvent.user_id == user.id, WatchEvent.media_id == media.id)
        .order_by(WatchEvent.watched_at, WatchEvent.id)
    )


async def _log(db, user, media):
    return (await db.execute(_events(user, media, WatchEvent.status, WatchEvent.episodes_watched))).all()


async def _times(db, user, media):
    return list((await db.scalars(_events(user, media, WatchEvent.watched_at))).all())


async def _age(db, days):
    """Move every logged event `days` into the past."""
    await db.execute(update(WatchEvent).values(watched_at=WatchEvent.watched_at - timedelta(days=days)))


async def _rewatch(db, user, media):
    await WatchEventDAO().append_rewatch(db, user.id, media.id, 12)


@pytest.mark.parametrize("status", [COMPLETED, ON_HOLD, DROPPED])
async def test_a_first_rating_logs_its_status(rated, status):
    db, user, media = rated
    await _rate(db, user, media, status, 5)
    assert await _log(db, user, media) == [(status, 5)]


async def test_a_first_event_is_dated_at_the_ratings_creation(rated):
    db, user, media = rated
    then = await db.scalar(select(func.now())) - timedelta(days=3)
    db.add(Ratings(user_id=user.id, media_id=media.id, rating=7.0, watch_status=ON_HOLD, created_at=then))
    await db.flush()
    assert await _times(db, user, media) == [then]


async def test_a_write_that_changes_neither_status_nor_episodes_logs_nothing(rated):
    db, user, media = rated
    await _rate(db, user, media, ON_HOLD, 5)
    await db.execute(update(Ratings).where(Ratings.media_id == media.id).values(rating=9.0, note="a note"))
    await _rate(db, user, media, ON_HOLD, 5)
    assert await _log(db, user, media) == [(ON_HOLD, 5)]


async def test_progress_under_one_status_moves_its_episodes_in_place(rated):
    db, user, media = rated
    await _rate(db, user, media, ON_HOLD, 3)
    await _age(db, 10)
    await _rate(db, user, media, ON_HOLD, 8)
    assert await _log(db, user, media) == [(ON_HOLD, 8)]


async def test_a_completion_after_a_pause_is_its_own_event_however_soon(rated):
    """Progress is never churn: the pause keeps its time."""
    db, user, media = rated
    await _rate(db, user, media, ON_HOLD, 19)
    await _age(db, 1)
    paused = await _times(db, user, media)
    await _rate(db, user, media, COMPLETED, 24)
    assert await _log(db, user, media) == [(ON_HOLD, 19), (COMPLETED, 24)]
    assert (await _times(db, user, media))[0] == paused[0]


async def test_a_downgrade_rewrites_the_completion_at_its_time(rated):
    db, user, media = rated
    await _rate(db, user, media, COMPLETED, 12)
    await _age(db, 40)
    completed = await _times(db, user, media)
    await _rate(db, user, media, DROPPED, 4)
    assert await _log(db, user, media) == [(DROPPED, 4)]
    assert await _times(db, user, media) == completed


async def test_a_downgrade_takes_the_rewatches_with_it(rated):
    db, user, media = rated
    await _rate(db, user, media, COMPLETED, 12)
    await _age(db, 40)
    await _rewatch(db, user, media)
    await _age(db, 10)
    await _rewatch(db, user, media)
    await _rate(db, user, media, ON_HOLD, 6)
    assert await _log(db, user, media) == [(ON_HOLD, 6)]


async def test_a_downgrade_back_to_the_pause_before_leaves_the_pause(rated):
    db, user, media = rated
    await _rate(db, user, media, ON_HOLD, 5)
    await _age(db, 20)
    paused = await _times(db, user, media)
    await _rate(db, user, media, COMPLETED, 12)
    await _age(db, 5)
    await _rewatch(db, user, media)
    await _rate(db, user, media, ON_HOLD, 9)
    assert await _log(db, user, media) == [(ON_HOLD, 9)]
    assert await _times(db, user, media) == [paused[0] - timedelta(days=5)]


async def test_a_downgrade_after_a_pause_to_the_other_status_keeps_both(rated):
    db, user, media = rated
    await _rate(db, user, media, ON_HOLD, 5)
    await _age(db, 20)
    await _rate(db, user, media, COMPLETED, 12)
    await _age(db, 5)
    completed = (await _times(db, user, media))[1]
    await _rate(db, user, media, DROPPED, 7)
    assert await _log(db, user, media) == [(ON_HOLD, 5), (DROPPED, 7)]
    assert (await _times(db, user, media))[1] == completed


async def test_on_hold_and_dropped_swapped_soon_after_rewrite_the_event(rated):
    db, user, media = rated
    await _rate(db, user, media, ON_HOLD, 5)
    await _age(db, 0.5)
    await _rate(db, user, media, DROPPED, 6)
    assert await _log(db, user, media) == [(DROPPED, 6)]


async def test_on_hold_and_dropped_swapped_later_are_two_events(rated):
    db, user, media = rated
    await _rate(db, user, media, ON_HOLD, 5)
    await _age(db, 2)
    await _rate(db, user, media, DROPPED, 6)
    assert await _log(db, user, media) == [(ON_HOLD, 5), (DROPPED, 6)]


async def test_a_swap_undone_soon_after_leaves_the_status_before(rated):
    db, user, media = rated
    await _rate(db, user, media, ON_HOLD, 5)
    await _age(db, 10)
    await _rate(db, user, media, DROPPED, 6)
    await _age(db, 0.5)
    await _rate(db, user, media, ON_HOLD, 7)
    assert await _log(db, user, media) == [(ON_HOLD, 7)]


async def test_deleting_the_rating_deletes_its_history(rated):
    db, user, media = rated
    await _rate(db, user, media, ON_HOLD, 5)
    await _age(db, 10)
    await _rate(db, user, media, COMPLETED, 12)
    await _rewatch(db, user, media)
    await db.execute(delete(Ratings).where(Ratings.media_id == media.id))
    assert await _log(db, user, media) == []
    await _rate(db, user, media, COMPLETED, 12)
    assert await _log(db, user, media) == [(COMPLETED, 12)]


async def test_deleting_the_user_or_the_media_leaves_no_events_and_no_error(rated):
    db, user, media = rated
    await _rate(db, user, media, ON_HOLD, 5)
    await db.execute(delete(Media).where(Media.id == media.id))
    second = await _media(db, -92002)
    await _rate(db, user, second, COMPLETED, 12)
    await UserDAO().delete(db, user)
    assert await db.scalar(select(func.count()).select_from(WatchEvent).where(WatchEvent.user_id == user.id)) == 0


async def test_the_backfill_makes_the_log_agree_with_the_ratings(rated):
    """Before the migration every event is a completion and a media's history can outlive its
    rating. After it: a pause before a late completion, a status for every unfinished rating,
    a downgrade's completions folded into its status, and no history without a rating."""
    db, user, media = rated
    paused_first, unfinished, downgraded, orphaned = [await _media(db, -92010 - i) for i in range(4)]
    for m, status, episodes in (
        (media, COMPLETED, 12), (paused_first, COMPLETED, 24), (unfinished, ON_HOLD, 3), (downgraded, DROPPED, 2),
        (orphaned, COMPLETED, 12),
    ):
        await _rate(db, user, m, status, episodes)
    # The migration runs the backfill before the trigger and the foreign key exist.
    await db.execute(text("ALTER TABLE ratings DISABLE TRIGGER watch_events_log"))
    await db.execute(text("ALTER TABLE watch_events DROP CONSTRAINT watch_events_rating_fkey"))
    await db.execute(delete(WatchEvent))
    now = await db.scalar(select(func.now()))
    await db.execute(update(Ratings).values(created_at=now - timedelta(days=30)))
    for m, days_ago in ((media, 30), (paused_first, 28), (downgraded, 25), (downgraded, 10), (orphaned, 30)):
        db.add(WatchEvent(user_id=user.id, media_id=m.id, status=COMPLETED, watched_at=now - timedelta(days=days_ago)))
    await db.flush()
    await db.execute(delete(Ratings).where(Ratings.media_id == orphaned.id))

    for statement in migration_module("a7c3e91f5b20").BACKFILL:
        await db.execute(text(statement))
    await db.execute(text("ALTER TABLE ratings ENABLE TRIGGER watch_events_log"))

    rated_at = now - timedelta(days=30)
    assert await _log(db, user, media) == [(COMPLETED, 12)]
    assert await _log(db, user, paused_first) == [(ON_HOLD, None), (COMPLETED, 24)]
    assert (await _times(db, user, paused_first))[0] == rated_at
    assert await _log(db, user, unfinished) == [(ON_HOLD, 3)]
    assert await _times(db, user, unfinished) == [rated_at]
    assert await _log(db, user, downgraded) == [(DROPPED, 2)]
    assert await _times(db, user, downgraded) == [now - timedelta(days=25)]
    assert await _log(db, user, orphaned) == []
