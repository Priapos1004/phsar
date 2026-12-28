"""Re-classify every Anime's media via the two-pass relation classifier.

Runs at lifespan startup (gated by `settings.RELATION_BACKFILL_ON_STARTUP`).
Idempotent: subsequent restarts find no changes and exit without touching
the catalog.

For each anime:
1. Load media + each media's `relation_edges` sidecar.
2. Any media with empty sidecar edges → lazily fetch
   `/anime/{mal_id}/relations` from MAL and populate. One MAL hit per
   stale media; the per-second rate limit caps the cold-start cost.
3. Build (nodes, edges) from media columns + sidecars.
4. Run the classifier; diff against current `Media.relation_type`.
5. If the canonical anchor changed, also rewrite `Anime.mal_id` /
   `title` / `name_eng` / `name_jap` from the new anchor media and
   regenerate the anime embedding (the embedding combines title fields).

`dry_run=True` walks the same paths but only logs the would-change rows.
Use this during the audit pause between step 5 and step 6 (see the plan)
to validate the new classifier against real catalog data before flipping
on writes.
"""

import logging
from datetime import UTC, datetime
from typing import TypedDict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.anime import Anime
from app.models.media import Media
from app.models.media_relation_edges import MediaRelationEdges
from app.seeders.split_candidate_backfiller import (
    detect_split_candidates_for_anime,
)
from app.services.anime_relation_service import ReclassifyDiff, reclassify_anime
from app.services.mal_scraper import MalScraper, parse_relation_edges
from app.services.spoiler_service import refresh_spoiler_cache_for_anime_ids

logger = logging.getLogger(__name__)


class BackfillDiff(ReclassifyDiff):
    anime_id: int
    anime_title: str


class BackfillSummary(TypedDict):
    anime_scanned: int
    anime_changed: int
    anime_failed: int
    media_reclassified: int
    anchor_changes: int
    diffs: list[BackfillDiff]


async def _ensure_media_edges(
    db: AsyncSession, scraper: MalScraper, media: Media,
) -> bool:
    """Populate `media.relation_edges.edges` lazily from MAL if the
    sidecar has never been fetched. Returns True if a MAL fetch
    happened, False if the sidecar was already synced (including the
    legitimate empty-relations case — standalone anime with no
    sequels/sides). Caller commits.

    Gates on `last_fetched_at is None` rather than `sidecar.edges`
    truthiness — the latter falsy-matched empty lists, so zero-
    relations anime re-fetched on every restart forever.
    """
    sidecar = media.relation_edges
    if sidecar is None:
        sidecar = MediaRelationEdges(edges=[])
        media.relation_edges = sidecar
    if sidecar.last_fetched_at is not None:
        return False
    raw = await scraper.fetch_relations(media.mal_id)
    fetched = [[target, rel] for target, rel in parse_relation_edges(raw)]
    sidecar.edges = fetched
    sidecar.last_fetched_at = datetime.now(UTC)
    logger.debug(
        "Backfiller fetched %d edges for media mal_id=%s", len(fetched), media.mal_id,
    )
    return True


async def backfill_relations(
    db: AsyncSession, *, dry_run: bool = False,
    anime_ids: set[int] | None = None,
) -> BackfillSummary:
    """Returns a BackfillSummary. Callers commit when `dry_run=False`.
    Pass `anime_ids` to scope the run to a subset (admin re-classify
    endpoint, tests).
    """
    stmt = select(Anime).options(
        selectinload(Anime.media).selectinload(Media.relation_edges),
    )
    if anime_ids is not None:
        stmt = stmt.where(Anime.id.in_(anime_ids))
    all_anime = (await db.execute(stmt)).scalars().all()

    summary: BackfillSummary = {
        "anime_scanned": len(all_anime),
        "anime_changed": 0,
        "anime_failed": 0,
        "media_reclassified": 0,
        "anchor_changes": 0,
        "diffs": [],
    }

    async with MalScraper() as scraper:
        for anime in all_anime:
            if not anime.media:
                continue

            # Capture PK + title BEFORE the try block — `session.rollback`
            # paths in the except branch expire every loaded instance,
            # so `anime.id` / `anime.title` would then trigger an async
            # lazy reload from inside the synchronous logger call,
            # which raises MissingGreenlet and escapes the except,
            # aborting the entire backfill loop (observed in prod on
            # a Jikan 504 burst).
            anime_id_for_log = anime.id
            anime_title_for_log = anime.title

            # Per-anime SAVEPOINT: a bad MAL response or embedding regen
            # failure rolls back only this anime's writes. A full
            # `session.rollback()` would expire every eager-loaded
            # Anime / Media / sidecar in the outer query — `lazy="raise"`
            # then blocks the next iteration's `media.relation_edges`
            # access and the whole loop dies. SAVEPOINT keeps the outer
            # transaction (and its loaded instance state) alive.
            try:
                async with db.begin_nested():
                    fetched_any = False
                    for media in anime.media:
                        if await _ensure_media_edges(db, scraper, media):
                            fetched_any = True

                    diff = await reclassify_anime(db, anime, dry_run=dry_run)

                    if diff is not None:
                        summary["anime_changed"] += 1
                        summary["media_reclassified"] += len(diff["reclassified"])
                        if diff["anchor_changed"]:
                            summary["anchor_changes"] += 1
                        summary["diffs"].append({
                            "anime_id": anime.id,
                            "anime_title": anime.title,
                            **diff,
                        })
                        logger.info(
                            "Backfiller %s: anime id=%d %r — %d media reclassified, "
                            "anchor_changed=%s, umbrella_drifted=%s",
                            "would change" if dry_run else "changing",
                            anime.id, anime.title,
                            len(diff["reclassified"]),
                            diff["anchor_changed"], diff["umbrella_drifted"],
                        )

                    # Co-located with reclassify_anime: any newly-fetched
                    # TERMINAL sidecar edges (this row was scraped before
                    # the v0.14.2 split-candidates change, so its Vigilante /
                    # Railgun-shape spin-offs had empty sidecars) may now
                    # surface disjoint chains.
                    # Per-anime SAVEPOINT covers both writes — atomic.
                    if not dry_run:
                        await detect_split_candidates_for_anime(
                            db, anime, detected_by="backfill",
                        )

                # Per-anime commit so lazily-fetched sidecar edges land
                # incrementally — a crash mid-run doesn't lose hours of
                # MAL pagination, and a follow-up dry-run inherits the
                # already-fetched sidecars instead of re-paying the rate-
                # limited round-trips. In dry_run mode this commits only
                # the sidecar fetches; reclassify never wrote.
                if fetched_any or (not dry_run and diff is not None):
                    await db.commit()
            except Exception:
                # SAVEPOINT already rolled back via begin_nested's exit.
                # Outer transaction + loaded instances stay valid.
                logger.exception(
                    "Backfiller failed on anime id=%d %r — skipping",
                    anime_id_for_log, anime_title_for_log,
                )
                summary["anime_failed"] += 1

    if summary["anime_changed"]:
        verb = "would change" if dry_run else "changed"
        logger.info(
            "Relation backfill: %d anime %s, %d media reclassified, %d anchor changes",
            summary["anime_changed"], verb, summary["media_reclassified"],
            summary["anchor_changes"],
        )

    if not dry_run:
        await refresh_spoiler_cache_for_anime_ids(db, [d["anime_id"] for d in summary["diffs"]])
    return summary
