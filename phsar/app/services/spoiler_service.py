"""Spoiler frontier computation with precomputed visibility cache.

Determines which media are "visible" (non-spoiler) for a user based on
their watch progress through each anime's main-story backbone.

Algorithm per anime (media sorted chronologically):
1. Extract anchor media (relation_type ∈ {'main', 'alternative_version'})
   in order. Alternative versions count as anchors because retellings
   like Evangelion's Rebuild Movies extend the story — a user who
   watched the 1995 TV shouldn't have Rebuild Movie 4 (a different
   ending) unblurred, but Movie 1 (an early retelling) is fair game.
2. No ratings → only first anchor visible (or first media overall).
3. With ratings → find last rated anchor → next unrated anchor is the
   frontier.
4. Everything up to and including the frontier is visible.
5. Everything after the frontier is spoiler-protected.

The visible media are stored in the `user_visible_media` table for fast reads; what
recomputes them: docs/features/spoilers.md, "The cache".
"""

import logging
from collections import defaultdict
from collections.abc import Collection
from typing import NamedTuple

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.daos.user_dao import UserDAO
from app.models.media import MAIN_STORY_RELATIONS, Media
from app.models.ratings import Ratings
from app.models.user_visible_media import UserVisibleMedia
from app.models.users import RoleType, Users
from app.schemas.rating_schema import SpoilerVisibility
from app.services.filter_service import chronological_media_key

logger = logging.getLogger(__name__)

user_dao = UserDAO()


# Relation types that act as spoiler-frontier anchors — each gates the next.
# `MAIN_STORY_RELATIONS` (models/media.py) is the shared definition and argues which
# types belong.
_ANCHOR_TYPES = MAIN_STORY_RELATIONS


class _MediaEntry(NamedTuple):
    """Lightweight media representation for frontier computation."""
    id: int
    relation_type: str
    season_year: int | None
    season_name: str | None
    mal_id: int


def _chronological_sort_key(m: _MediaEntry) -> tuple:
    """Thin adapter over `chronological_media_key` for the local `_MediaEntry`
    projection — keeps the frontier walk in lockstep with anime_search_service
    and media_search_service via the shared helper."""
    return chronological_media_key(m.season_year, m.season_name, m.mal_id)


def compute_visible_media(
    media_by_anime: dict[int, list[_MediaEntry]],
    rated_media_ids: set[int],
) -> set[int]:
    """Pure function: compute which media IDs are visible given the frontier algorithm.

    Returns a set of media IDs that should NOT be spoiler-protected.
    """
    visible: set[int] = set()

    for _anime_id, media_list in media_by_anime.items():
        sorted_media = sorted(media_list, key=_chronological_sort_key)

        # Anchor indices: main + alternative_version, in air-date order.
        anchor_indices = [
            i for i, m in enumerate(sorted_media)
            if m.relation_type in _ANCHOR_TYPES
        ]

        if not anchor_indices:
            # No anchor media — show only the first media.
            if sorted_media:
                visible.add(sorted_media[0].id)
            continue

        last_rated_anchor_idx = -1
        for idx in anchor_indices:
            if sorted_media[idx].id in rated_media_ids:
                last_rated_anchor_idx = idx

        if last_rated_anchor_idx == -1:
            frontier_idx = anchor_indices[0]
        else:
            frontier_idx = None
            for idx in anchor_indices:
                if idx > last_rated_anchor_idx and sorted_media[idx].id not in rated_media_ids:
                    frontier_idx = idx
                    break

            if frontier_idx is None:
                # All anchors rated — everything is visible.
                for m in sorted_media:
                    visible.add(m.id)
                continue

        # Visible: everything up to the frontier, plus any individually rated
        # media beyond it (e.g. a side story the user explicitly watched)
        assert frontier_idx is not None  # the all-rated case continued above
        for i, m in enumerate(sorted_media):
            if i <= frontier_idx or m.id in rated_media_ids:
                visible.add(m.id)

    return visible


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------

async def _fetch_media_by_anime(
    db: AsyncSession, anime_ids: Collection[int] | None,
) -> dict[int, list[_MediaEntry]]:
    """The minimal media fields the frontier needs, grouped by anime; the whole
    catalogue's when `anime_ids` is None."""
    stmt = select(
        Media.id, Media.anime_id, Media.relation_type,
        Media.anime_season_year, Media.anime_season_name, Media.mal_id,
    )
    if anime_ids is not None:
        stmt = stmt.where(Media.anime_id.in_(anime_ids))
    grouped: dict[int, list[_MediaEntry]] = defaultdict(list)
    for row in (await db.execute(stmt)).all():
        grouped[row.anime_id].append(_make_entry(row))
    return grouped


def _make_entry(row) -> _MediaEntry:
    return _MediaEntry(
        id=row.id,
        relation_type=row.relation_type.value,
        season_year=row.anime_season_year,
        season_name=row.anime_season_name.value if row.anime_season_name else None,
        mal_id=row.mal_id,
    )


async def _fetch_media_ids(
    db: AsyncSession, model: type[Ratings] | type[UserVisibleMedia], user_id: int, anime_ids: Collection[int] | None,
) -> set[int]:
    """The media the user's rows of `model` name, within those anime (all when None)."""
    stmt = select(model.media_id).where(model.user_id == user_id)
    if anime_ids is not None:
        stmt = stmt.join(Media, model.media_id == Media.id).where(Media.anime_id.in_(anime_ids))
    return set((await db.execute(stmt)).scalars())


# ---------------------------------------------------------------------------
# Write: update the precomputed cache
# ---------------------------------------------------------------------------

async def _replace_user_visible_media(
    db: AsyncSession, user_id: int, visible_ids: set[int], anime_ids: Collection[int] | None,
) -> bool:
    """Make the user's stored rows within those anime (all when None) `visible_ids`, writing only
    what differs; True when anything did."""
    stored = await _fetch_media_ids(db, UserVisibleMedia, user_id, anime_ids)
    if gone := stored - visible_ids:
        await db.execute(delete(UserVisibleMedia).where(
            UserVisibleMedia.user_id == user_id, UserVisibleMedia.media_id.in_(gone),
        ))
    if new := visible_ids - stored:
        # executemany: compiling one statement over a new user's thousands of rows would hold the event loop.
        await db.execute(
            pg_insert(UserVisibleMedia).on_conflict_do_nothing(),
            [{"user_id": user_id, "media_id": mid} for mid in new],
        )
    await db.flush()
    return bool(gone or new)


async def recompute_visibility(db: AsyncSession, user_id: int, anime_ids: Collection[int] | None) -> bool:
    """Bring the user's stored visible media for those anime (the whole catalogue when None) up to
    date; True when they changed. Does NOT commit. The caller holds `UserDAO.lock`, except for a user
    nobody else can write for yet, and everything is read here, after it, so of two recomputes the
    later one reads the newer catalogue."""
    media_by_anime = await _fetch_media_by_anime(db, anime_ids)
    rated_ids = await _fetch_media_ids(db, Ratings, user_id, anime_ids)
    visible_ids = compute_visible_media(media_by_anime, rated_ids)
    return await _replace_user_visible_media(db, user_id, visible_ids, anime_ids)


async def refresh_spoiler_cache_for_anime_ids(db: AsyncSession, anime_ids: Collection[int] | None) -> int:
    """Recompute those anime (the whole catalogue when None) for every non-restricted user, after
    a catalogue change; returns how many users' rows changed. Commits per user, so one poisoned
    user doesn't abort the rest: theirs stay stale until the next recompute, at the latest the
    next boot's. Which change passes which anime: docs/features/spoilers.md, "The cache".

    CONTRACT: the per-user commit/rollback loop expires every ORM instance
    in `db` (rollback expires unconditionally, even with
    expire_on_commit=False). Callers MUST capture any ORM scalars they still
    need (e.g. `str(anime.uuid)` for the return value) BEFORE calling this —
    reading them afterwards triggers an async lazy reload → MissingGreenlet.
    """
    if anime_ids is not None and not anime_ids:
        return 0
    user_ids = (
        await db.execute(
            select(Users.id).where(Users.role != RoleType.RestrictedUser)
        )
    ).scalars().all()
    changed = 0
    for user_id in user_ids:
        try:
            await user_dao.lock(db, user_id)
            changed += await recompute_visibility(db, user_id, anime_ids)
            await db.commit()
        except Exception:
            await db.rollback()
            logger.exception("Spoiler-cache recompute failed for user %s — skipping", user_id)
    return changed


# ---------------------------------------------------------------------------
# Read: query the precomputed cache
# ---------------------------------------------------------------------------

async def get_spoiler_visibility(db: AsyncSession, user_id: int) -> SpoilerVisibility:
    """Read visible media UUIDs from the precomputed cache. Fast indexed query."""
    stmt = (
        select(Media.uuid)
        .join(UserVisibleMedia, UserVisibleMedia.media_id == Media.id)
        .where(UserVisibleMedia.user_id == user_id)
    )
    result = await db.execute(stmt)
    visible_uuids = [row[0] for row in result.all()]
    return SpoilerVisibility(visible_media_uuids=visible_uuids)


async def get_visible_media_ids(db: AsyncSession, user_id: int) -> set[int]:
    """Read visible media IDs from the precomputed cache for search filtering."""
    return await _fetch_media_ids(db, UserVisibleMedia, user_id, None)
