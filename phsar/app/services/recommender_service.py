"""The recommender's reads around `recommender_compute`, which holds the numerics:
docs/features/recommender.md."""

import hashlib
import logging
import math
import os
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import NamedTuple
from uuid import UUID

import anyio
import numpy as np
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.job_versions import make_job
from app.daos.job_dao import JobDAO
from app.daos.rating_dao import RatingDAO
from app.daos.recommendation_dao import CATALOGUE_INPUTS, RecommendationDAO
from app.daos.search_filters import utc_today
from app.daos.user_dao import UserDAO
from app.daos.watch_event_dao import WatchEventDAO
from app.exceptions import AnimeNotFoundByUuidError, RatingNotFoundError
from app.models.job import JobKind, JobStatus
from app.models.user_settings import NameLanguage
from app.schemas.media_filter_schema import CatalogueSearchFilters, RatedState, SortKey
from app.schemas.rating_schema import HistoryStart, HistoryStartRating
from app.schemas.recommendation_schema import AnimeRecommendation, NotRanked
from app.seeders.browse_seeder import CAROUSELS
from app.services import recommender_audit
from app.services import recommender_compute as rc
from app.services.filter_service import chronological_media_key
from app.services.job_worker import job_worker
from app.services.rating_service import rated_state_of
from app.services.user_settings_service import settings_row

logger = logging.getLogger(__name__)
rating_dao = RatingDAO()
recommendation_dao = RecommendationDAO()
user_dao = UserDAO()
watch_event_dao = WatchEventDAO()
# The hidden-gem bonus reads the Hidden gems carousel's own thresholds, and a test pins the filters
# it checks to the carousel's, so the two can't drift.
HIDDEN_GEM = next(c for c in CAROUSELS if c.key == "hidden-gems").params
# The recommender's CPU work runs in threads, one per core and never fewer than two, the nightly
# replay's and a request's beside it, so a burst of stale rankings queues rather than crowding the
# cores.
_cpu = anyio.CapacityLimiter(max(2, os.cpu_count() or 2))
# The Home row's own search, the one read whose results are the row the exposure log records.
_ROW = next(c for c in CAROUSELS if c.key == "recommended").params
# The last catalogue built, under the key `load_catalogue` gives it: every ranking reads one, and
# building it costs about what a ranking does.
_catalogue: tuple[tuple, rc.Catalogue] | None = None


class History(NamedTuple):
    """One user's rows as `recommender_compute.ledger` takes them."""
    ratings: list[rc.RatingRow]
    listings: list[rc.ListingRow]
    franchise: dict[int, tuple[bool, int | None]]


async def load_catalogue(db: AsyncSession) -> rc.Catalogue:
    """The catalogue as the map sees it, built in a thread, since it is CPU work, and kept while
    the rows it is built from stand (`RecommendationDAO.catalogue_key`)."""
    global _catalogue
    # Read before the rows it fingerprints: a write landing between rebuilds once more, never less.
    key = await recommendation_dao.catalogue_key(db)
    if _catalogue is None or _catalogue[0] != key:
        stars, media = await recommendation_dao.catalogue(db)
        cat = await anyio.to_thread.run_sync(rc.catalogue, stars, media, chronological_media_key, HIDDEN_GEM, limiter=_cpu)
        _catalogue = (key, cat)
    return _catalogue[1]


async def load_log_start(db: AsyncSession) -> float:
    """When the watchlist's log began, as `ledger`'s `listed_from`: inf without one."""
    start = await recommendation_dao.log_start(db)
    return start.timestamp() if start else math.inf


async def _rated(db: AsyncSession, user_id: int, *, picker: bool = False) -> list[tuple[rc.RatingRow, Row]]:
    """Each rating as `recommender_compute` takes it, its log attached, beside its row."""
    logs: dict[int, list[tuple[float, str, int | None]]] = defaultdict(list)
    for e in await watch_event_dao.log(db, user_id):
        logs[e.media_id].append((e.watched_at.timestamp(), e.status.value, e.episodes_watched))
    return [
        (rc.RatingRow(r.media_id, r.rating, r.episodes_watched, tuple(logs[r.media_id])), r)
        for r in await rating_dao.history(db, user_id, picker=picker)
    ]


async def load_history(db: AsyncSession, user_id: int) -> History:
    ratings = [row for row, _ in await _rated(db, user_id)]
    listings = rc.listings_from_log([
        (e.media_id, e.kind.value, e.priority, e.tag, e.at.timestamp())
        for e in await recommendation_dao.watchlist_events(db, user_id)
    ])
    return History(ratings, listings, await recommendation_dao.franchise(db, user_id))


async def load_stretches(db: AsyncSession, user_id: int) -> list[recommender_audit.Stretch]:
    return [
        recommender_audit.Stretch(
            s.anime_id, s.best_rank, s.concept.value if s.concept else None,
            s.created_at.timestamp(), s.last_seen_at.timestamp(),
        )
        for s in await recommendation_dao.stretches(db, user_id)
    ]


async def load_hot_setting(db: AsyncSession, user_id: int) -> list[tuple[float, str]]:
    """The user's hot level over time, as `recommender_audit.watch_through` takes it."""
    return [(at.timestamp(), str(value)) for at, value in await recommendation_dao.hot_setting(db, user_id)]


async def load_hot_log(db: AsyncSession, user_id: int) -> list[recommender_audit.HotStretch]:
    """The user's hot log, as `recommender_audit.watch_through` takes it."""
    return [
        recommender_audit.HotStretch(
            s.anime_id, s.created_at.timestamp(), s.closed_at.timestamp() if s.closed_at else math.inf,
            tuple(r.value for r in s.reasons), float((s.finale - rc.EPOCH).days) if s.finale else math.inf,
        )
        for s in await recommendation_dao.hot_log(db, user_id)
    ]


async def load_ledger(db: AsyncSession, cat: rc.Catalogue, user_id: int, history_start: int | None) -> rc.Ledger:
    """One user's history as `recommender_compute` takes it; `history_start` as
    `RecommendationDAO.inputs` carries it."""
    h = await load_history(db, user_id)
    override = next((r.start for r in h.ratings if r.media_id == history_start), None)
    led = partial(rc.ledger, cat, h.ratings, h.listings, override, franchise=h.franchise,
                  listed_from=await load_log_start(db))
    return await anyio.to_thread.run_sync(led, limiter=_cpu)


def _key(inputs: Row) -> str:
    """`inputs` hashed in two halves: docs/features/recommender.md, "Serving". A column
    `CATALOGUE_INPUTS` doesn't list is the user's, so a setting added to `inputs` reads as activity
    rather than hiding among the quiet."""
    values = inputs._mapping
    own = tuple(v for c, v in values.items() if c not in CATALOGUE_INPUTS)
    rest = (rc.version(), utc_today().isoformat(), *(values[c] for c in CATALOGUE_INPUTS))
    return ".".join(hashlib.sha256(repr(half).encode()).hexdigest() for half in (own, rest))


def _own(key: str) -> str | None:
    """A key's own half; None for a key without halves."""
    own, halves, _ = key.partition(".")
    return own if halves else None


async def ensure_fresh(db: AsyncSession, user_id: int, *, expose: bool = False) -> None:
    """Recompute the user's stored ranking when anything it reads has changed since, and with
    `expose` log its Home row as seen once per ranking: docs/features/recommender.md, "Serving" and
    "The exposure log". Commits whenever it took the lock."""
    inputs = await recommendation_dao.inputs(db, user_id)
    key = _key(inputs)
    stored = await recommendation_dao.stored(db, user_id)
    if stored and stored.inputs_key == key and (stored.exposed or not expose):
        return
    # Read again under the lock: a concurrent request may have done either half.
    stored = await recommendation_dao.lock(db, user_id)
    stale = stored.inputs_key != key
    if stale:
        try:
            async with db.begin_nested():
                await _recompute(db, user_id, inputs, key, await load_catalogue(db), await recommendation_dao.kept(db, user_id))
        except Exception:
            logger.exception("Recommender recompute failed for user %s", user_id)
            stale = False
    if expose and (stale or not stored.exposed):
        await recommendation_dao.expose(db, user_id, datetime.now(UTC))
    await db.commit()  # releases the lock


async def _recompute(
    db: AsyncSession, user_id: int, inputs: Row, key: str, cat: rc.Catalogue, kept: bytes | None,
) -> tuple[rc.Ranking, rc.Ledger]:
    """Rank and store, resumed from `kept`, under the caller's lock and commit."""
    led = await load_ledger(db, cat, user_id, inputs.history_start)
    ranking, keep = await anyio.to_thread.run_sync(
        partial(_rank, cat, led, time.time(), inputs.recommend_hot.value, kept), limiter=_cpu,
    )
    await recommendation_dao.replace(db, user_id, ranking.tiles, key)
    await recommendation_dao.log_hot(db, user_id, {
        anime: (reasons, rc.EPOCH + timedelta(days=int(finale)) if math.isfinite(finale) else None)
        for anime, (reasons, finale) in ranking.hot_anime.items()
    }, datetime.now(UTC))
    if keep is not None:
        await recommendation_dao.keep(db, user_id, keep)
    return ranking, led


async def refresh(db: AsyncSession, user_id: int, cat: rc.Catalogue) -> recommender_audit.UserAudit:
    """Replay the user's ranking from nothing, logging no exposure: no one has read it yet. Audits it
    against the ranking it replaces (`recommender_audit.audit`). One transaction, committed once at
    the end, which the dispatcher's restore check relies on."""
    stored = await recommendation_dao.lock(db, user_id)  # first, as it tells a user who is gone
    inputs = await recommendation_dao.inputs(db, user_id)
    before = await recommendation_dao.ranking(db, user_id)
    stretches = await load_stretches(db, user_id)
    hot_setting, hot_log = await load_hot_setting(db, user_id), await load_hot_log(db, user_id)
    key = _key(inputs)
    ranking, led = await _recompute(db, user_id, inputs, key, cat, None)
    await db.commit()
    was = _own(stored.inputs_key)
    group = "unknown" if was is None else "quiet" if was == _own(key) else "active"
    return recommender_audit.audit(group, before, ranking, recommender_audit.watch_through(led, cat, stretches, hot_setting, hot_log))


def _rank(
    cat: rc.Catalogue, led: rc.Ledger, now: float, level: str, kept: bytes | None,
) -> tuple[rc.Ranking, bytes | None]:
    """`rank`, resumed from the past the last ranking kept, and the past this one keeps, None when
    it is that one unchanged: one thread, since reading and writing that past is CPU work too."""
    past = rc.Resume.from_bytes(kept) if kept else None
    ranking = rc.rank(cat, led, now, level=level, kept=past)
    return ranking, None if ranking.kept is past else ranking.kept.to_bytes()


async def enqueue_refresh(db: AsyncSession, *, not_before_at: datetime) -> UUID | None:
    """None while one is queued or running, so a cron retry cannot queue a second."""
    if await JobDAO().count_active_by_kind(db, JobKind.recommender_refresh):
        return None
    job = make_job(JobKind.recommender_refresh, status=JobStatus.queued, not_before_at=not_before_at)
    db.add(job)
    await db.commit()
    job_worker.notify()
    return job.uuid


async def for_anime(
    db: AsyncSession, user_id: int, anime_uuid: UUID, name_language: NameLanguage,
) -> AnimeRecommendation:
    """The anime page's dot: docs/features/recommender.md, "Serving"."""
    facts = await recommendation_dao.standing(db, user_id, anime_uuid)
    if facts is None:
        raise AnimeNotFoundByUuidError(str(anime_uuid))
    await ensure_fresh(db, user_id)
    ranked = await recommendation_dao.reasons(db, user_id, [facts.anime_id], per_anime=True, name_language=name_language)
    if facts.anime_id in ranked:
        return AnimeRecommendation(recommendation=ranked[facts.anime_id])
    rated = await rated_state_of(db, user_id, facts.anime_id)
    return AnimeRecommendation(not_ranked=not_ranked(facts.on_map, facts.aired_main, facts.listed, rated))


def not_ranked(on_map: bool, aired_main: bool, listed: bool, rated: RatedState | None) -> NotRanked:
    """Why the ranking left an anime out: docs/features/recommender.md, "Serving". Its rated-state
    branch is held to `state` by `test_the_candidate_rule_agrees_with_the_rated_state`."""
    if not on_map:
        return "off_map"
    if not aired_main:
        return "unaired"
    if listed:
        return "waiting"
    if rated in (RatedState.MAIN, RatedState.ALL):
        return "finished"
    return "dropped" if rated is RatedState.DROPPED else "waiting"


def is_row(query: str, sort: SortKey, filters: CatalogueSearchFilters) -> bool:
    """Whether an anime search is the Home row's own (`_ROW`), the only one that logs the row as
    seen: docs/features/recommender.md, "The exposure log"."""
    return not query and {**filters.model_dump(exclude_defaults=True), "sort": sort} == _ROW


async def ensure_fresh_for(
    db: AsyncSession, user_id: int, sort: SortKey | None, filters: CatalogueSearchFilters, *, expose: bool = False,
) -> None:
    """`ensure_fresh` for a search that reads the ranking: `expose` for the row's own (`is_row`)."""
    if sort == SortKey.FOR_YOU or filters.recommended is not None:
        await ensure_fresh(db, user_id, expose=expose)


async def history_start(db: AsyncSession, user_id: int) -> HistoryStart:
    """`/ratings/history-start`'s answer: the import rule over the user's ratings alone, without
    the catalogue the ranking reads. Only anime on the map count, as they do for the ranking."""
    chosen = (await settings_row(db, user_id)).history_start_rating_id
    timed = sorted(await _rated(db, user_id, picker=True), key=lambda rr: (rr[0].start, rr[1].id))
    mapped = [(row, r) for row, r in timed if r.on_map]

    def column(value) -> np.ndarray:
        return np.array([value(r) for _, r in mapped], dtype=float)

    of, t, hours, _ = rc.media_events(
        [row for row, _ in mapped], column(lambda r: r.episodes or math.nan), column(lambda r: r.duration_seconds or math.nan),
    )
    keep, _ = rc.natural_events(t, hours, [mapped[i][1].anime_id for i in of.tolist()], None)
    return HistoryStart(
        detected=next((mapped[i][1].uuid for i in of[keep].tolist()), None),
        chosen=next((r.uuid for _, r in timed if r.id == chosen), None),
        ratings=[
            HistoryStartRating(
                uuid=r.uuid, title=r.title, name_eng=r.name_eng, name_jap=r.name_jap, cover_image=r.cover_image,
                at=datetime.fromtimestamp(row.start, UTC),
            )
            for row, r in timed
        ],
    )


async def choose_history_start(db: AsyncSession, user_id: int, rating_uuid: UUID | None) -> None:
    """Start the user's own order at one of their ratings, or, with None, at the detected one."""
    await user_dao.lock(db, user_id)
    settings = await settings_row(db, user_id)
    rating_id = None
    if rating_uuid is not None:
        rating = await rating_dao.get_by_field(db, uuid=rating_uuid, user_id=user_id)
        if rating is None:
            raise RatingNotFoundError(str(rating_uuid))
        rating_id = rating.id
    settings.history_start_rating_id = rating_id
    await db.commit()
