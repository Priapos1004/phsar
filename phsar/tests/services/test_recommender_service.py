"""`recommender_service` and the stored ranking around it, mostly against a real database. The
ranking itself is stubbed: what it computes is `recommender_compute`'s, tested there."""

import asyncio
import math
import re
import time
import typing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import numpy as np
import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.db import async_session_maker
from app.daos.recommendation_dao import ROW, for_you_key, recommendation_of
from app.daos.search_filters import aired_by_id
from app.daos.user_dao import UserDAO
from app.daos.watch_event_dao import WatchEventDAO
from app.exceptions import (
    DatabaseRestoredError,
    RecommenderRefreshStoppedError,
    UserSettingsNotFoundError,
)
from app.models.anime import Anime
from app.models.galaxy import GalaxyFit, GalaxyGroup, GalaxyStar
from app.models.genre import Genre, GenreType
from app.models.media import (
    AIRING_STATUS_NOT_YET_AIRED,
    Media,
    RelationType,
    SeasonType,
)
from app.models.media_genre import MediaGenre
from app.models.media_relation_edges import MediaRelationEdges
from app.models.ratings import Ratings, WatchStatus
from app.models.recommendation import (
    HotReason,
    Recommendation,
    RecommendationConcept,
    RecommendationExposure,
    RecommendationResume,
    RecommendationState,
    RecommendationVerdict,
)
from app.models.tag import Tag
from app.models.user_settings import HotSetting, NameLanguage, UserSettings
from app.models.user_settings_event import UserSettingsEvent
from app.models.users import Users
from app.models.watchlist import Watchlist
from app.models.watchlist_event import WatchlistEvent
from app.schemas.recommendation_schema import ReasonLine, Timing
from app.services import recommender_audit, recommender_dispatcher, recommender_service
from app.services import recommender_compute as rc
from app.services.filter_service import chronological_media_key
from tests._database import migration_module
from tests._helpers import (
    NoopProgressReporter,
    fake_job,
    make_user,
    media_kwargs,
    premiere_columns,
)

# A refresh's audit where nothing it measures moved, for the stubs standing in for `refresh`.
QUIET = recommender_audit.UserAudit("quiet", 0, 0, 1.0, {}, (0, 0), [])


class Ranking:
    """Stands in for `recommender_compute.rank`: returns `tiles` after `delay` seconds, counts its
    calls and records the past each was handed. The past it keeps is named after its call, or with
    `unchanged` is the one it was handed."""

    def __init__(self, monkeypatch, delay: float = 0.0):
        self.calls = 0
        self.delay = delay
        self.tiles: list[rc.Tile] = []
        self.hot: dict[int, tuple[tuple[str, ...], float]] = {}  # the anime it reads hot, with their facts
        self.handed: list[str | None] = []
        self.levels: list[str] = []  # the hot level each call was handed
        self.unchanged = False
        monkeypatch.setattr(rc, "rank", self)

    def __call__(self, *args, kept=None, level="all", **kwargs):
        self.calls += 1
        self.handed.append(kept and kept.shape)
        self.levels.append(level)
        time.sleep(self.delay)
        if self.unchanged and kept is not None:
            return rc.Ranking(self.tiles, kept, {}, (0, 0, 0.6), self.hot)
        past = rc.Resume(f"call {self.calls}", 0, np.array([], dtype="U16"), {}, {}, {}, np.zeros(1, dtype=np.int64), {})
        return rc.Ranking(self.tiles, past, {}, (0, 0, 0.6), self.hot)

    def rank(self, *anime_ids):
        """Every anime Recommended outside the hot tier, in this order."""
        self.tiles = [rc.Tile(a, i, "recommended", False, "mal", ()) for i, a in enumerate(anime_ids, start=1)]


@pytest.fixture
async def world(db_session, monkeypatch):
    """A user with settings and a list, and three one-media anime."""
    user = await make_user(db_session, "rec-user")
    tag = Tag(user_id=user.id, name="Watchlist", is_default=True)
    db_session.add_all([UserSettings(user_id=user.id), tag])
    anime = [Anime(mal_id=-92000 - i, title=f"A-9200{i}-rec") for i in range(3)]
    db_session.add_all(anime)
    await db_session.flush()
    media = [Media(**media_kwargs(a.id, a.mal_id)) for a in anime]
    db_session.add_all(media)
    await db_session.flush()
    return db_session, user, tag, anime, media, Ranking(monkeypatch)


async def test_the_ranking_recomputes_once_per_change_of_its_inputs(world, monkeypatch):
    """Its key's own half moves with what the user changes, and only with that."""
    db, user, tag, anime, media, ranking = world
    own = []

    async def fresh():
        await recommender_service.ensure_fresh(db, user.id)
        own.append(recommender_service._own((await recommender_service.recommendation_dao.stored(db, user.id)).inputs_key))
        return ranking.calls

    def moved():
        return own[-1] != own[-2]

    assert await fresh() == 1
    assert await fresh() == 1
    rated = Ratings(user_id=user.id, media_id=media[0].id, rating=7.0, watch_status=WatchStatus.completed)
    db.add(rated)
    await db.flush()
    assert await fresh() == 2 and moved()
    await WatchEventDAO().append_rewatch(db, user.id, media[0].id, None)  # a rewatch writes no rating
    assert await fresh() == 3 and moved()
    db.add(Watchlist(user_id=user.id, media_id=media[1].id, tag_id=tag.id, priority=2))
    await db.flush()
    assert await fresh() == 4 and moved()
    await db.execute(update(UserSettings).where(UserSettings.user_id == user.id).values(recommend_hot=HotSetting.none))
    assert await fresh() == 5 and moved() and ranking.levels[-1] == "none"
    await db.execute(update(UserSettings).where(UserSettings.user_id == user.id).values(history_start_rating_id=rated.id))
    assert await fresh() == 6 and moved()
    # A merge moves a rated and a listed media to another anime without touching their rows.
    await db.execute(update(Media).where(Media.id.in_([media[0].id, media[1].id])).values(anime_id=anime[2].id))
    assert await fresh() == 7 and not moved()
    await _on_map(db, anime[1])
    assert await fresh() == 8 and not moved()
    monkeypatch.setattr(recommender_service, "utc_today", lambda: date(2099, 1, 1))
    assert await fresh() == 9 and not moved()
    assert await fresh() == 9


async def test_the_audit_reads_the_hot_setting_over_time(world):
    """The settings' history as `watch_through` takes it: all from the settings row's creation,
    then the level chosen."""
    db, user, *_ = world
    await db.execute(update(UserSettings).where(UserSettings.user_id == user.id).values(recommend_hot=HotSetting.finale_3_days))
    assert [level for _, level in await recommender_service.load_hot_setting(db, user.id)] == ["all", "finale_3_days"]


async def test_each_stored_ranking_logs_what_read_hot(world):
    """Anime 0 and 1 read hot, then anime 1 alone: 0's stretch closes at the second ranking, 1's
    stays open, its facts unchanged. A third ranking moves 1's finale: its stretch closes and one
    with the new facts opens. The audit reads them so, an undated finale as inf."""
    db, user, _, anime, _, ranking = world
    finale = float((date(2027, 1, 5) - rc.EPOCH).days)
    ranking.hot = {anime[0].id: (("soon",), math.inf), anime[1].id: (("airing",), finale)}
    await recommender_service.ensure_fresh(db, user.id)
    ranking.hot = {anime[1].id: (("airing",), finale)}
    await db.execute(update(UserSettings).where(UserSettings.user_id == user.id).values(recommend_hot=HotSetting.none))
    await recommender_service.ensure_fresh(db, user.id)
    read = {h.anime: h for h in await recommender_service.load_hot_log(db, user.id)}
    assert set(read) == {anime[0].id, anime[1].id}
    assert read[anime[0].id].closed < math.inf and read[anime[0].id].finale == math.inf
    assert read[anime[1].id].closed == math.inf
    assert (read[anime[1].id].reasons, read[anime[1].id].finale) == (("airing",), finale)
    ranking.hot = {anime[1].id: (("airing",), math.inf)}
    await db.execute(update(UserSettings).where(UserSettings.user_id == user.id).values(recommend_hot=HotSetting.airing))
    await recommender_service.ensure_fresh(db, user.id)
    one = sorted((h for h in await recommender_service.load_hot_log(db, user.id) if h.anime == anime[1].id), key=lambda h: h.opened)
    assert [(h.finale, h.closed == math.inf) for h in one] == [(finale, False), (math.inf, True)]


async def test_the_migration_rewrites_the_hot_settings_history(world):
    """On becomes all, off none, and back again on the way down, each safe to run twice; no other
    setting's history moves."""
    db, user, *_ = world
    await db.execute(delete(UserSettingsEvent).where(UserSettingsEvent.user_id == user.id))
    now = datetime.now(UTC)
    db.add_all([UserSettingsEvent(user_id=user.id, setting="recommend_hot", value=v, at=now) for v in (True, False)])
    db.add(UserSettingsEvent(user_id=user.id, setting="theme", value="green", at=now))
    await db.flush()

    async def values():
        return sorted((await db.execute(
            select(UserSettingsEvent.value).where(UserSettingsEvent.user_id == user.id, UserSettingsEvent.setting == "recommend_hot")
        )).scalars(), key=str)

    migration = migration_module("84a71e1f3042")
    for _ in range(2):
        await db.execute(text(migration.EVENTS))
    assert await values() == ["all", "none"]
    for _ in range(2):
        await db.execute(text(migration.EVENTS_BACK))
    assert await values() == [False, True]
    assert await db.scalar(select(UserSettingsEvent.value).where(
        UserSettingsEvent.user_id == user.id, UserSettingsEvent.setting == "theme",
    )) == "green"


async def test_the_next_ranking_resumes_from_the_past_the_last_one_kept(world):
    """The first ranking replays from nothing; the next, after a new rating, from the past the
    first kept, and keeps its own in its place."""
    db, user, _, _, media, ranking = world
    await recommender_service.ensure_fresh(db, user.id)
    db.add(Ratings(user_id=user.id, media_id=media[0].id, rating=7.0, watch_status=WatchStatus.completed))
    await db.flush()
    await recommender_service.ensure_fresh(db, user.id)
    assert ranking.handed == [None, "call 1"]
    kept = rc.Resume.from_bytes(await recommender_service.recommendation_dao.kept(db, user.id))
    assert kept is not None and kept.shape == "call 2"


async def test_an_unchanged_past_is_not_written_again(world, monkeypatch):
    """A recompute that resumed at the end of the kept past, as a new day's does, leaves the stored
    one as it is."""
    db, user, *_, ranking = world
    await recommender_service.ensure_fresh(db, user.id)
    writes = []
    monkeypatch.setattr(recommender_service.recommendation_dao, "keep", lambda *args: writes.append(args))
    monkeypatch.setattr(recommender_service, "utc_today", lambda: date(2099, 1, 1))
    ranking.unchanged = True
    await recommender_service.ensure_fresh(db, user.id)
    assert ranking.calls == 2 and writes == []


async def test_a_refresh_replays_from_nothing_and_leaves_its_row_to_the_next_read(world):
    """A refresh replays even a fresh ranking from nothing and logs no exposure. The next read logs
    its row, though its inputs are the ones the last read logged, and a read after that nothing."""
    db, user, _, anime, _, ranking = world
    a, b, _ = (x.id for x in anime)
    ranking.rank(a)
    await recommender_service.ensure_fresh(db, user.id, expose=True)
    ranking.rank(b)
    await recommender_service.refresh(db, user.id, await recommender_service.load_catalogue(db))
    assert ranking.handed == [None, None]
    kept = rc.Resume.from_bytes(await recommender_service.recommendation_dao.kept(db, user.id))
    assert kept is not None and kept.shape == "call 2"
    assert (await _stretches(db, user))[0] == [(a, 1)]
    await recommender_service.ensure_fresh(db, user.id, expose=True)
    logged, at = await _stretches(db, user)
    assert logged == [(a, 1), (b, 1)]
    await recommender_service.ensure_fresh(db, user.id, expose=True)
    assert ranking.calls == 2 and (await _stretches(db, user))[1] == at


async def test_a_refresh_audits_its_ranking_against_the_one_it_replaces(world):
    """Quiet when the user changed nothing since the ranking it replaces, active when they rated
    since, unknown when that ranking's key has no halves; the turnover counts the anime new to the
    row."""
    db, user, _, anime, media, ranking = world
    a, b, _ = (x.id for x in anime)
    cat = await recommender_service.load_catalogue(db)
    ranking.rank(a)
    await recommender_service.ensure_fresh(db, user.id)
    ranking.rank(b, a)
    quiet = await recommender_service.refresh(db, user.id, cat)
    assert (quiet.group, quiet.turnover) == ("quiet", 1)
    db.add(Ratings(user_id=user.id, media_id=media[0].id, rating=7.0, watch_status=WatchStatus.completed))
    await db.flush()
    assert (await recommender_service.refresh(db, user.id, cat)).group == "active"
    await db.execute(update(RecommendationState).where(RecommendationState.user_id == user.id).values(inputs_key="0" * 64))
    assert (await recommender_service.refresh(db, user.id, cat)).group == "unknown"


async def test_a_refresh_finds_a_pick_on_the_row_it_was_picked_from(world):
    """Anime a shown on the row, then finished: the refresh reads it from the log as offered at
    its place there, under its heading."""
    db, user, _, anime, media, ranking = world
    await _on_map(db, anime[0])
    ranking.rank(anime[0].id)
    await recommender_service.ensure_fresh(db, user.id, expose=True)
    db.add(Ratings(user_id=user.id, media_id=media[0].id, rating=7.0, watch_status=WatchStatus.completed,
                   created_at=datetime.now(UTC) + timedelta(minutes=1)))
    await db.flush()
    audit = await recommender_service.refresh(db, user.id, await recommender_service.load_catalogue(db))
    assert audit.picks == [(1, "mal")]


async def _on_map(db, *anime):
    fit = GalaxyFit(models=b"", params={})
    db.add(fit)
    await db.flush()
    sector = GalaxyGroup(fit_id=fit.id, number=0, auto_name="Sector", x=0.0, y=0.0)
    db.add(sector)
    await db.flush()
    db.add_all(GalaxyStar(
        anime_id=a.id, sector_id=sector.id, region_id=sector.id, x=0.0, y=0.0, z10=[0.0] * 10,
        features=[0.0], uncertainty=0.0, between=False, trained=True,
    ) for a in anime)
    await db.flush()


@pytest.fixture
async def ranked():
    """Three users with a ranking, committed: a refresh that fails rolls its session back."""
    async with async_session_maker() as db:
        users = [await make_user(db, f"rec-refresh-{i}") for i in range(3)]
        db.add_all(UserSettings(user_id=u.id) for u in users)
        db.add_all(RecommendationState(user_id=u.id, inputs_key="") for u in users)
        await db.commit()
    yield users
    async with async_session_maker() as db:
        await db.execute(delete(Users).where(Users.id.in_([u.id for u in users])))
        await db.commit()


@pytest.mark.parametrize("failing", [(0, 2), (0, 1)])
async def test_the_refresh_counts_a_failed_user_and_stops_at_two_in_a_row(ranked, monkeypatch, failing):
    """Every user with a ranking is replayed in full; a failing one is recorded by uuid and the rest
    go on, a success between two failures included, and two in a row stop the job with what it had.
    A failure is placed at the innermost line of the app's own code, here past numpy's frames."""
    bad = {ranked[i].id for i in failing}
    seen = []

    async def refresh(db, user_id, cat):
        seen.append(user_id)
        if user_id in bad:
            rc.Resume.from_bytes(b"no past")  # raises inside numpy
        return QUIET

    monkeypatch.setattr(recommender_service, "refresh", refresh)
    monkeypatch.setattr(recommender_dispatcher, "ProgressReporter", NoopProgressReporter)
    async with async_session_maker() as db:
        job = fake_job()
        if failing == (0, 1):
            with pytest.raises(RecommenderRefreshStoppedError) as stopped:
                await recommender_dispatcher.recommender_refresh_dispatcher(db, job)
            assert seen[-2:] == [ranked[0].id, ranked[1].id]
            summary = stopped.value.partial_summary
        else:
            summary = await recommender_dispatcher.recommender_refresh_dispatcher(db, job)
            assert seen[-3:] == [u.id for u in ranked]
    assert summary["refreshed"] == len(seen) - 2 == summary["drift"]["quiet"]["users"]
    # Every user with a ranking, the ones a stop left untried included.
    assert summary["users"] == len(seen) + (failing == (0, 1))
    assert [f["user_uuid"] for f in summary["failed_users"]] == [str(ranked[i].uuid) for i in failing]
    failure = summary["failed_users"][0]
    assert failure["error"].startswith("ValueError: ")
    assert re.fullmatch(r"recommender_compute\.py:\d+", failure["at"])


async def test_a_user_without_settings_is_no_deleted_one(db_session):
    """The refresh would skip them each night without a word."""
    user = await make_user(db_session, "rec-no-settings")
    with pytest.raises(UserSettingsNotFoundError):
        await recommender_service.refresh(db_session, user.id, await recommender_service.load_catalogue(db_session))


async def test_the_refresh_skips_the_users_deleted_since_it_listed_them(ranked, monkeypatch):
    """Two in a row, which as failures would stop the job."""
    gone = {u.id for u in ranked[:2]}
    replay = recommender_service.refresh
    seen = []

    async def refresh(db, user_id, cat):
        seen.append(user_id)
        if user_id not in gone:
            return QUIET
        async with async_session_maker() as other:
            await other.execute(delete(Users).where(Users.id == user_id))
            await other.commit()
        return await replay(db, user_id, cat)

    monkeypatch.setattr(recommender_service, "refresh", refresh)
    monkeypatch.setattr(recommender_dispatcher, "ProgressReporter", NoopProgressReporter)
    async with async_session_maker() as db:
        summary = await recommender_dispatcher.recommender_refresh_dispatcher(db, fake_job())
    assert summary["refreshed"] == summary["users"] == len(seen) - 2
    assert summary["failed_users"] == []


@pytest.mark.parametrize(("last", "killed"), [(False, False), (True, False), (True, True)],
                         ids=["next-user", "last-committed-first", "last-connection-killed"])
async def test_a_restore_during_the_refresh_stops_it(world, monkeypatch, last, killed):
    """The users and catalogue the refresh read belong to the replaced database, so no user after a
    restore is refreshed from them, and the job stops as restored, the last user's included: whether
    the restore terminated that user's connection or its commit landed first, in the replaced
    database, it is not the user's failure. That the check follows the connection, which is what
    keeps a stale write out, no test here can tell."""
    db, user, *_ = world
    other = await make_user(db, "rec-restored")  # the newest user, so refreshed last
    db.add_all(RecommendationState(user_id=u.id, inputs_key="") for u in (user, other))
    await db.flush()
    during = other if last else user  # a restore starts while this user refreshes
    seen = []

    async def refresh(db, user_id, cat):
        seen.append(user_id)
        if killed and user_id == during.id:
            raise ConnectionError("terminated by the restore")
        return QUIET

    monkeypatch.setattr(db, "rollback", AsyncMock())  # the test's own transaction holds the rows
    monkeypatch.setattr(recommender_service, "refresh", refresh)
    monkeypatch.setattr(recommender_dispatcher, "restores", lambda: int(during.id in seen))
    monkeypatch.setattr(recommender_dispatcher, "ProgressReporter", NoopProgressReporter)
    with pytest.raises(DatabaseRestoredError) as stopped:
        await recommender_dispatcher.recommender_refresh_dispatcher(db, fake_job())
    assert seen[-1] == during.id and stopped.value.partial_summary["failed_users"] == []


async def test_a_failed_recompute_serves_the_ranking_stored_before(world, monkeypatch):
    """A recompute failing after it wrote half its ranking rolls back to the stored one, which the
    read serves rather than failing, and the next read tries again."""
    db, user, _, anime, media, ranking = world
    dao = recommender_service.recommendation_dao
    ranking.rank(anime[0].id, anime[1].id)
    await recommender_service.ensure_fresh(db, user.id)
    key = (await dao.stored(db, user.id)).inputs_key

    async def fail(*args):
        raise RuntimeError("the past failed to store")

    keep = dao.keep
    monkeypatch.setattr(dao, "keep", fail)  # after `replace` wrote the new ranking
    db.add(Ratings(user_id=user.id, media_id=media[2].id, rating=7.0, watch_status=WatchStatus.completed))
    await db.flush()
    ranking.rank(anime[2].id)
    await recommender_service.ensure_fresh(db, user.id)
    assert [a for a, *_ in await dao.ranking(db, user.id)] == [anime[0].id, anime[1].id]
    assert (await dao.stored(db, user.id)).inputs_key == key
    monkeypatch.setattr(dao, "keep", keep)
    await recommender_service.ensure_fresh(db, user.id)
    assert [a for a, *_ in await dao.ranking(db, user.id)] == [anime[2].id]


async def test_the_history_start_lists_every_rating_in_order_with_the_detected_start(world):
    """Six anime of a 12 × 24-minute season in one morning read as the import, so the next
    day's rating is the detected start. Inserted newest first, so the order is the event
    times', not the ids'. An anime off the map is listed but never detected."""
    db, user, _, _, _, _ = world
    anime = [Anime(mal_id=-92100 - i, title=f"A-9210{i}-start") for i in range(8)]
    db.add_all(anime)
    await db.flush()
    media = [Media(**media_kwargs(a.id, a.mal_id, episodes=12, duration_seconds=1440)) for a in anime]
    db.add_all(media)
    await _on_map(db, *anime[:7])
    morning = datetime(2026, 3, 3, 9, tzinfo=UTC)
    at = [morning + timedelta(minutes=i) for i in range(6)] + [morning + timedelta(days=1), morning + timedelta(hours=20)]
    ratings = [Ratings(user_id=user.id, media_id=m.id, rating=7.0, watch_status=WatchStatus.completed, created_at=t)
               for m, t in zip(media, at, strict=True)]
    for r in reversed(ratings):
        db.add(r)
        await db.flush()

    start = await recommender_service.history_start(db, user.id)
    assert [r.uuid for r in start.ratings] == [r.uuid for r in [*ratings[:6], ratings[7], ratings[6]]]
    assert (start.detected, start.chosen) == (ratings[6].uuid, None)
    await recommender_service.choose_history_start(db, user.id, ratings[5].uuid)
    assert (await recommender_service.history_start(db, user.id)).chosen == ratings[5].uuid


async def _stretches(db, user):
    rows = (await db.execute(
        select(RecommendationExposure.anime_id, RecommendationExposure.best_rank, RecommendationExposure.last_seen_at,
               RecommendationExposure.open)
        .where(RecommendationExposure.user_id == user.id).order_by(RecommendationExposure.id)
    )).all()
    return [(a, r) for a, r, *_ in rows], {a: at for a, _, at, is_open in rows if is_open}


async def test_the_row_logs_one_stretch_per_spell_in_it_not_per_recompute(world, monkeypatch):
    db, user, _, anime, _, ranking = world
    a, b, c = (x.id for x in anime)
    day = iter(date(2099, 1, d) for d in range(1, 10))

    async def recompute():
        today = next(day)
        monkeypatch.setattr(recommender_service, "utc_today", lambda: today)
        await recommender_service.ensure_fresh(db, user.id, expose=True)

    ranking.rank(a, b)
    await recompute()
    opened, first = await _stretches(db, user)
    assert opened == [(a, 1), (b, 2)]
    ranking.rank(b, a)
    await recompute()
    kept, later = await _stretches(db, user)
    assert kept == [(a, 1), (b, 1)]
    assert later[a] > first[a]
    ranking.rank(c, a)
    await recompute()
    stretches, open_ = await _stretches(db, user)
    assert stretches == [(a, 1), (b, 1), (c, 1)] and set(open_) == {a, c}
    ranking.rank(b, a, c)
    await recompute()
    assert (await _stretches(db, user))[0] == [(a, 1), (b, 1), (c, 1), (b, 1)]


async def test_the_row_is_the_recommended_outside_the_hot_tier(world):
    """A ranked anime and a hot-tier one ahead of a Recommended one: the row opens with the
    Recommended one, numbered by its place in the row and filed under its heading."""
    db, user, _, anime, _, ranking = world
    a, b, c = (x.id for x in anime)
    ranking.tiles = [
        rc.Tile(a, 1, "ranked", False, None, ()), rc.Tile(b, 2, "recommended", True, "finale", ()),
        rc.Tile(c, 3, "recommended", False, "genre", ()),
    ]
    await recommender_service.ensure_fresh(db, user.id, expose=True)
    assert (await _stretches(db, user))[0] == [(c, 1)]
    # The audit's Home row is the logged one (`recommender_audit.home_row`).
    assert recommender_audit.home_row(await recommender_service.recommendation_dao.ranking(db, user.id)) == [c]
    assert await db.scalar(select(RecommendationExposure.concept).where(RecommendationExposure.user_id == user.id)) == (
        RecommendationConcept.GENRE
    )


async def test_the_anime_page_reads_a_fresh_ranking_without_logging_the_row(world):
    """One anime's dot is not the row: Home logs the row on its own next read, from the ranking
    the page's read computed."""
    db, user, _, anime, _, ranking = world
    ranking.rank(anime[0].id)
    out = await recommender_service.for_anime(db, user.id, anime[0].uuid, NameLanguage.romaji)
    assert out.not_ranked is None and out.recommendation is not None
    assert out.recommendation.verdict is RecommendationVerdict.RECOMMENDED
    assert ranking.calls == 1 and (await _stretches(db, user))[0] == []
    await recommender_service.ensure_fresh(db, user.id, expose=True)
    assert ranking.calls == 1 and (await _stretches(db, user))[0] == [(anime[0].id, 1)]


@pytest.mark.parametrize(("case", "reason"), [
    ("off the map, finished", "off_map"),
    ("unaired, listed", "unaired"),
    ("unaired past its date, listed", "unaired"),
    ("listed, finished", "waiting"),
    ("finished", "finished"),
    ("dropped", "dropped"),
    ("on hold", "waiting"),
])
async def test_an_anime_left_out_of_the_ranking_says_why(world, case, reason):
    """The order of the reasons: each case also holds what would give a later one, so the first
    that applies wins. The stubbed ranking leaves every anime out, so this cannot tell whether
    the compute would; `test_the_candidate_rule_agrees_with_the_rated_state` holds that."""
    db, user, tag, anime, media, _ = world
    a, m = anime[0], media[0]
    if not case.startswith("off the map"):
        await _on_map(db, a)
    if case.startswith("unaired"):
        await db.execute(update(Media).where(Media.id == m.id).values(airing_status=AIRING_STATUS_NOT_YET_AIRED))
    if "past its date" in case:
        await db.execute(update(Media).where(Media.id == m.id).values(**premiere_columns(date(2020, 1, 1))))
    if "listed" in case:
        db.add(Watchlist(user_id=user.id, media_id=m.id, tag_id=tag.id, priority=2))
    status = {"finished": WatchStatus.completed, "dropped": WatchStatus.dropped, "on hold": WatchStatus.on_hold}
    if watched := next((s for word, s in status.items() if case.endswith(word)), None):
        db.add(Ratings(user_id=user.id, media_id=m.id, rating=7.0, watch_status=watched))
    await db.flush()
    out = await recommender_service.for_anime(db, user.id, a.uuid, NameLanguage.romaji)
    assert (out.recommendation, out.not_ranked) == (None, reason)


async def test_a_deleted_account_leaves_no_recommender_rows(world):
    db, user, tag, anime, media, ranking = world
    db.add(Watchlist(user_id=user.id, media_id=media[0].id, tag_id=tag.id, priority=1))
    ranking.rank(anime[0].id, anime[1].id)
    await recommender_service.ensure_fresh(db, user.id)
    await UserDAO().delete(db, user)
    for model in (Recommendation, RecommendationState, RecommendationResume, RecommendationExposure, WatchlistEvent):
        assert await db.scalar(select(func.count()).select_from(model).where(model.user_id == user.id)) == 0


async def test_the_history_reads_the_watchlists_log(world):
    """Listings come from the log's events, and the history counts as whole from the
    log's first row."""
    db, user, tag, _, media, _ = world
    db.add(Watchlist(user_id=user.id, media_id=media[0].id, tag_id=tag.id, priority=2))
    await db.flush()
    await db.execute(update(Watchlist).where(Watchlist.media_id == media[0].id).values(priority=1))
    history = await recommender_service.load_history(db, user.id)
    assert [(x.media_id, x.priority, x.until) for x in history.listings] == [(media[0].id, 1, None)]
    start = await db.scalar(select(func.min(WatchlistEvent.created_at)))
    assert await recommender_service.load_log_start(db) == start.timestamp()


async def test_the_catalogue_tells_a_date_from_a_year(world):
    """A year MAL gives alone still ages an anime, by its January 1st, but is no day it ended:
    read as one, a finished anime would be said to have ended so many days ago. Nor is the premiere
    of a media whose end is a year."""
    db, _, _, anime, media, _ = world
    await _on_map(db, *anime)
    for m, columns in zip(media, (
        {"anime_season_year": 2006}, {**premiere_columns(date(2019, 4, 27)), "aired_to_year": 2019},
        premiere_columns(date(2019, 4, 27)),
    ), strict=True):
        await db.execute(update(Media).where(Media.id == m.id).values(columns))
    _, rows = await recommender_service.recommendation_dao.catalogue(db)
    read = {r.media_id: (r.finished_on, r.premiere_day, r.season_key) for r in rows}
    spring = date(2019, 4, 27)
    assert [read[m.id] for m in media] == [
        (None, date(2006, 1, 1), None), (None, spring, 20192), (spring, spring, 20192),
    ]


async def test_the_finale_agrees_with_latest_aired(db_session):
    """Over a finished main story the ranking dates the last finale as the Latest aired sort does,
    and has none exactly where the sort knows only a year: their shared columns, combined twice. They
    part on a season airing without an end date, which has no finale in the ranking, while the sort
    stays at the last finish."""
    def ran(start, end=None, **columns):
        return {"aired_from": start, "aired_to": end, **columns}

    march, year_2019 = ran(date(2019, 1, 6), date(2019, 3, 24)), {"aired_to_year": 2019}
    stories = [
        [march],
        [ran(date(2017, 1, 8), date(2017, 6, 25)), ran(date(2018, 4, 1), **year_2019)],
        [ran(date(2016, 4, 3), **year_2019), ran(date(2017, 1, 8), date(2017, 6, 25))],
        [march, ran(date(2019, 7, 1), **year_2019)],
        [march, {"anime_season_year": 2016}],
        [march, {"anime_season_year": 2020}],
        [{"anime_season_year": 2020}],
    ]
    anime = [Anime(mal_id=-94000 - i, title=f"A-9400{i}-ends") for i in range(len(stories))]
    db_session.add_all(anime)
    await db_session.flush()
    db_session.add_all(
        Media(**media_kwargs(a.id, a.mal_id * 10 - i, **part)) for a, parts in zip(anime, stories, strict=True)
        for i, part in enumerate(parts)
    )
    await db_session.flush()
    await _on_map(db_session, *anime)
    cat = rc.catalogue(*await recommender_service.recommendation_dao.catalogue(db_session), chronological_media_key)
    finale = rc.state(cat, rc.DAY * 30000, np.zeros(0, dtype=np.int64), np.zeros(0, dtype="U9")).finale
    places = await aired_by_id(db_session, [a.id for a in anime], per_anime=True)
    read = [finale[cat.row_of[a.id]] for a in anime]
    assert [None if math.isnan(d) else rc.EPOCH + timedelta(days=d) for d in read] == [places[a.id].finale_on for a in anime]
    assert [places[a.id].finale_year for a in anime] == [None, 2019, 2019, None, None, 2020, 2020]


async def test_the_sql_watching_order_matches_the_projects(db_session):
    """The order `for_you_key` gives one ranked anime's media is `chronological_media_key`'s."""
    anime = Anime(mal_id=-93000, title="A-93000-chrono")
    db_session.add(anime)
    await db_session.flush()
    seasons = [(2021, SeasonType.Spring, 5), (2020, SeasonType.Fall, 9), (None, None, 1), (2021, SeasonType.Winter, 7),
               (2021, SeasonType.Spring, 3), (2020, None, 4), (2021, None, 2)]
    for year, season, mal in seasons:
        db_session.add(Media(**media_kwargs(anime.id, -93000 - mal, anime_season_year=year, anime_season_name=season)))
    user = await make_user(db_session, "rec-chrono")
    db_session.add(Recommendation(
        user_id=user.id, anime_id=anime.id, rank=1, verdict=RecommendationVerdict.RECOMMENDED, held=False, lines=[],
    ))
    await db_session.flush()
    rows = (await db_session.execute(
        select(Media.anime_season_year, Media.anime_season_name, Media.mal_id)
        .join(Recommendation, recommendation_of(user.id, Media.anime_id))
        .where(Media.anime_id == anime.id).order_by(*for_you_key(per_anime=False)[1])
    )).all()
    assert list(rows) == sorted(rows, key=lambda r: chronological_media_key(r[0], r[1], r[2]))


async def test_concurrent_recomputes_for_one_user_compute_once(db_engine, monkeypatch):
    """Two requests finding a stored ranking stale at once: the second waits on the first's
    lock and finds it fresh. Runs on committed rows, so it cleans up after itself."""
    ranking = Ranking(monkeypatch, delay=0.3)
    sessions = async_sessionmaker(db_engine, expire_on_commit=False)
    async with sessions() as db:
        user = await make_user(db, "rec-concurrent")
        db.add(UserSettings(user_id=user.id))
        await db.commit()
    try:
        async def request():
            async with sessions() as db:
                await recommender_service.ensure_fresh(db, user.id)
        await request()
        monkeypatch.setattr(recommender_service, "utc_today", lambda: date(2099, 1, 1))
        await asyncio.gather(request(), request())
        assert ranking.calls == 2
    finally:
        async with sessions() as db:
            await db.execute(delete(Users).where(Users.id == user.id))
            await db.commit()


async def _added_media(db, anime, media, monkeypatch):
    db.add(Media(**media_kwargs(anime[0].id, -92100)))


async def _deleted_media(db, anime, media, monkeypatch):
    await db.execute(delete(Media).where(Media.id == media[0].id))


async def _updated_media(db, anime, media, monkeypatch):
    # A later transaction's stamp: this test's own transaction would stamp the one it inserted with.
    await db.execute(update(Media).where(Media.id == media[0].id).values(anime_id=anime[1].id, modified_at=func.clock_timestamp()))


async def _added_genre(db, anime, media, monkeypatch):
    genre = Genre(name="G-92000-rec", genre_type=GenreType.Genres)
    db.add(genre)
    await db.flush()
    db.add(MediaGenre(media_id=media[0].id, genre_id=genre.id))


async def _added_link(db, anime, media, monkeypatch):
    db.add(MediaRelationEdges(media_id=media[0].id, edges=[[media[1].mal_id, "sequel"]]))


async def _refit(db, anime, media, monkeypatch):
    await _on_map(db, anime[0])


@pytest.mark.parametrize("change", [_added_media, _deleted_media, _updated_media, _added_genre, _added_link, _refit])
async def test_the_catalogue_is_kept_until_a_row_it_is_built_from_changes(world, monkeypatch, change):
    """Every ranking reads one catalogue, built again only once a write moved what it was built
    from, and read-only, since every user shares it."""
    db, _, _, anime, media, _ = world
    kept = await recommender_service.load_catalogue(db)
    assert await recommender_service.load_catalogue(db) is kept
    with pytest.raises(ValueError, match="read-only"):
        kept.anime_id[:] = 0
    await change(db, anime, media, monkeypatch)
    await db.flush()
    assert await recommender_service.load_catalogue(db) is not kept


async def test_the_catalogue_leaves_an_unstarted_retelling_out_of_the_awaited_story(world):
    """What the query marks reaches the ranking: an announced remake is main story, but not in the
    awaited one an unlisted anime is judged over."""
    db, _, _, anime, media, _ = world
    await _on_map(db, anime[0])
    remake = Media(**media_kwargs(
        anime[0].id, -92200, airing_status=AIRING_STATUS_NOT_YET_AIRED, relation_type=RelationType.AlternativeVersion))
    db.add(remake)
    await db.flush()
    cat = await recommender_service.load_catalogue(db)
    row = cat.row_of[anime[0].id]
    assert cat.main[cat.position_of[remake.id]]
    assert cat.awaited_of[row] == [cat.position_of[media[0].id]]


def test_listings_follow_the_log():
    """An add or a change opens a stretch, closing the one before; a removal closes it. The entry
    age starts at an add or a raise, and a list move or a lowered priority keeps it."""
    t = 1_000.0
    events = [(1, "added", 3, 7, t), (2, "added", 2, None, t + 1), (1, "changed", 1, 7, t + 2),
              (2, "changed", 2, 8, t + 3), (2, "changed", 3, 8, t + 4), (2, "removed", 3, 8, t + 5),
              (1, "removed", 1, 7, t + 6), (1, "added", 2, 8, t + 7)]
    assert rc.listings_from_log(events) == [
        rc.ListingRow(1, 3, t, t + 2, 7, t), rc.ListingRow(2, 2, t + 1, t + 3, None, t + 1),
        rc.ListingRow(2, 2, t + 3, t + 4, 8, t + 1), rc.ListingRow(2, 3, t + 4, t + 5, 8, t + 1),
        rc.ListingRow(1, 1, t + 2, t + 6, 7, t + 2), rc.ListingRow(1, 2, t + 7, None, 8, t + 7),
    ]


def test_the_hidden_gem_bonus_reads_every_filter_of_its_carousel():
    """The bonus re-checks the carousel's rule over the catalogue: a filter added to the
    carousel has to reach `recommender_compute.catalogue` too."""
    assert set(recommender_service.HIDDEN_GEM) - {"sort"} == {"score_min", "scored_by_min", "scored_by_max"}


def test_the_stored_concepts_are_the_rankings():
    """The concepts a tile can carry, the stored enum, the schema's line per concept and its
    timing's facets all agree, so a concept added to the ranking has to reach every one."""
    lines = typing.get_args(typing.get_args(ReasonLine)[0])
    assert [c.value for c in RecommendationConcept] == list(rc.CONCEPTS)
    assert [r.value for r in HotReason] == list(rc.HOT_REASONS)  # in order: every list of reasons takes it
    assert {s.value for s in HotSetting} == {"all", "airing", "none", *rc.FINALE_WITHIN}
    assert [typing.get_args(line.model_fields["concept"].annotation)[0] for line in lines] == list(rc.CONCEPTS)
    assert set(typing.get_args(Timing.model_fields["facet"].annotation)) == set(rc.DUE)


CLIENT_REFINEMENTS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "stores" / "browseRefinements.ts"


def test_the_exposure_row_is_as_long_as_home_s():
    """The exposure log covers what Home shows: `ROW` is the frontend's `ROW_SIZE`."""
    match = re.search(r"export const ROW_SIZE = (\d+);", CLIENT_REFINEMENTS.read_text())
    assert match, f"no ROW_SIZE in {CLIENT_REFINEMENTS}"
    assert int(match[1]) == ROW
