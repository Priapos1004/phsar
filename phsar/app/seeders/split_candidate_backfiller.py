"""Backfill SplitCandidate rows for anime with disjoint substance-passing
chains under one row (the BNHA→Vigilante / Toaru Index→Railgun shape).

Two entry points:
- `detect_split_candidates_for_anime` — one anime, loaded by the caller.
- `backfill_split_candidates` — standalone seeder that walks every
  Anime in the catalog. Used by lifespan + the admin re-trigger
  endpoint. Caller commits.

Both call the pure `find_disjoint_franchises` function on the same
(nodes, edges) shape the classifier already understands — see
[app/services/relation_classifier.py].
"""

import logging
from typing import TypedDict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.daos.split_candidate_dao import SplitCandidateDAO
from app.models.anime import Anime
from app.models.media import Media
from app.services.anime_relation_service import build_classifier_graph
from app.services.relation_classifier import (
    classify_anime_relations,
    find_disjoint_franchises,
)

logger = logging.getLogger(__name__)

split_candidate_dao = SplitCandidateDAO()


class SplitBackfillSummary(TypedDict):
    anime_scanned: int
    candidates_inserted: int


def _clusters_of(anime: Anime) -> list[dict]:
    """The disjoint chains to split off the anime in its current graph state,
    as SplitCandidate stores them. Empty when there is nothing to split."""
    if not anime.media:
        return []

    graph, edges = build_classifier_graph(anime.media)
    _, anchor = classify_anime_relations(graph, edges)
    if anchor is None:
        return []

    # Edges as lists, the way JSONB reads them back, so refreshing a pending
    # row that hasn't changed usually writes nothing.
    return [
        {
            "member_mal_ids": list(f["member_mal_ids"]),
            "substance_member_mal_ids": list(f["substance_member_mal_ids"]),
            "suggested_anchor_mal_id": f["suggested_anchor_mal_id"],
            "bridge_edges": [list(e) for e in f["bridge_edges"]],
        }
        for f in find_disjoint_franchises(graph, edges, anchor)
    ]


async def detect_split_candidates_for_anime(
    db: AsyncSession, anime: Anime, detected_by: str,
) -> None:
    """Bring the anime's pending SplitCandidate in line with its current graph
    state.

    Requires `anime.media` + each media's `relation_edges` sidecar to be
    loaded by the caller (typical pattern is selectinload during the
    enclosing query). Caller commits.
    """
    if clusters := _clusters_of(anime):
        await split_candidate_dao.upsert_pending(
            db, anime_id=anime.id, clusters=clusters, detected_by=detected_by,
        )
    else:
        await split_candidate_dao.withdraw_pending(db, [anime.id])


async def backfill_split_candidates(
    db: AsyncSession, anime_ids: set[int] | None = None,
) -> SplitBackfillSummary:
    """Walk every Anime (or `anime_ids` subset), emit SplitCandidates for any
    that contain disjoint substance-passing main chains, and withdraw the
    pending ones of the rest.

    Used at lifespan startup (after relation_backfiller lands TERMINAL
    sidecars) and by the admin re-trigger endpoint. Pure structural
    detection, no MAL calls — fast even on large catalogs.

    Caller commits. Idempotent: re-running over an unchanged catalog
    inserts zero new rows.
    """
    stmt = select(Anime).options(
        selectinload(Anime.media).selectinload(Media.relation_edges),
    )
    if anime_ids is not None:
        stmt = stmt.where(Anime.id.in_(anime_ids))
    all_anime = (await db.execute(stmt)).scalars().all()

    inserted = 0
    nothing_to_split = []
    for anime in all_anime:
        clusters = _clusters_of(anime)
        if not clusters:
            nothing_to_split.append(anime.id)
        elif await split_candidate_dao.upsert_pending(
            db, anime_id=anime.id, clusters=clusters, detected_by="backfill",
        ):
            inserted += 1
    # At once: a statement per anime takes seconds over the whole catalogue.
    withdrawn = await split_candidate_dao.withdraw_pending(db, nothing_to_split)

    if inserted or withdrawn:
        logger.info(
            "Split-candidate backfill: %d anime scanned, %d new candidates, %d withdrawn",
            len(all_anime), inserted, withdrawn,
        )

    return {
        "anime_scanned": len(all_anime),
        "candidates_inserted": inserted,
    }
