import logging
from typing import Any, NamedTuple
from uuid import UUID

from sqlalchemy import and_, case, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from app.daos.base_dao import recency_order
from app.daos.base_mal_id_dao import MalIdDAO
from app.daos.delete_candidate_dao import awaiting_review_mal_ids
from app.daos.rating_dao import note_passes
from app.daos.recommendation_dao import personal_sort
from app.daos.search_filters import (
    apply_anime_having_filters,
    apply_anime_pre_filters,
    description_passes,
    fetch_search_results,
    ranked_by,
    sort_key,
    sort_order,
    title_match_passes,
    title_match_score,
    top_percent_of,
    top_percents,
    weighted_mean_score_expr,
    weighted_mean_votes_expr,
    weighted_score_expr,
)
from app.models.anime import Anime
from app.models.media import (
    AIRING_STATUS_CURRENTLY_AIRING,
    AIRING_STATUS_NOT_YET_AIRED,
    Media,
    RelationType,
)
from app.models.media_freshness import MediaFreshness
from app.models.media_genre import MediaGenre
from app.models.media_studio import MediaStudio
from app.models.user_settings import NameLanguage
from app.schemas.media_filter_schema import (
    ASCENDING_SORTS,
    CatalogueSearchFilters,
    SearchType,
    SortDir,
    SortKey,
)
from app.services.vector_embedding_service import generate_query_embedding

logger = logging.getLogger(__name__)

# Tier 3 of the nightly sweep: only weekly-probe franchises whose latest
# main media aired within this window. Older main-only franchises fall
# back to the long-tail safety nets (tier 4, or tier 5 once aged out).
# Longer than a year: MAL's data settles within the first, but this
# window also paces the relations probe (docs/features/jobs.md, "Step 2"),
# and sequels still get announced for franchises two to three years old.
SWEEP_RECENT_MAIN_YEARS = 3
# ...and refreshes them on this cadence.
SWEEP_WEEKLY_DAYS = 7

# Long-tail border. Media not airing / stabilizing / on the weekly cycle are
# refreshed only on this safety net. Shared by the media-level selection atoms
# AND the count-only anime atoms so there is exactly one source of truth.
SWEEP_LONG_TAIL_DAYS = 90

# Tier 5: media whose premiere is this far in the past have effectively frozen MAL
# metadata, so they sit on a slower net than the 90-day long tail. The long cycle
# is the TERMINAL bucket (docs/features/jobs.md#what-counts-as-due), so halving the
# cadence for the aged cohort is what keeps its draw flat.
#
# Implemented as a per-row WINDOW on the single long-tail atom rather than as a
# fifth OR-branch: a separate branch would need tier 4 narrowed by `not_(archival)`
# to not shadow it, and that coupling is the kind you forget. See `_media_sweep_atoms`.
SWEEP_ARCHIVAL_AGE_YEARS = 10
SWEEP_ARCHIVAL_DAYS = 180

# Tier 2: burn the initial stability sampling for the first N sweeps of a
# row's life. One threshold shared by the media selection atoms, the anime
# count-card atoms, and the probe gate so media and anime stay consistent.
SWEEP_STABILIZE_THRESHOLD = 3


class _SweepAtoms(NamedTuple):
    """Anime-level cycle-membership atoms for the admin Overview count card
    (`count_by_sweep_tier_priority`). Pure roll-ups of the anime's MEDIA tiers,
    so the anime breakdown stays consistent with the media breakdown — an anime
    inherits its most-urgent media's tier under the priority cascade.

    All three read columns off `_anime_sweep_cte`, which rolls the media up in
    one pass; the stabilizing tier reads that CTE's `min_stable` directly and so
    isn't an atom here.
    """
    airing_now: Any
    weekly_cycle: Any
    archival: Any


class _MediaSweepAtoms(NamedTuple):
    """Media-level analogue of `_SweepAtoms` (v0.14.8). The same four-tier
    cascade, but every atom is a DIRECT predicate on the media row + its
    `MediaFreshness` sidecar rather than a correlated EXISTS against an
    anime's children. This is the whole point of the media-level
    conversion: a still-airing umbrella's stable side-stories each evaluate
    `airing_now=False`, `weekly_cycle=False`, `still_stabilizing=False`
    individually, so only the genuinely-due media surface — One Piece no
    longer drags its 68 finished members through a refresh every night.

    Consumers mirror the anime split: `select_due_media_for_sweep` wants
    DUE (membership AND staleness); `count_media_by_sweep_tier_priority`
    wants membership ONLY.
    """
    airing_now: Any
    still_stabilizing: Any
    weekly_cycle: Any
    archival: Any
    due_weekly: Any
    due_long_tail: Any


def _on_weekly_cycle():
    """The tier-3 membership predicate: a Main that aired within the recent-main window, or
    a media still "Not yet aired" after its premiere date — a date that slipped or a release
    MAL hasn't caught up on, which the weekly cycle shows within a week rather than the long
    tail within months. It stays weekly until MAL moves its status, so a project shelved
    past its date checks weekly for good; a year-only premiere pads to January 1st, so its
    media checks weekly from then on.

    Shared verbatim by the media atoms and the anime roll-up (`_anime_sweep_cte` wraps it in
    `bool_or`), because the two grains have to agree on it by definition: an anime is in the
    weekly cycle exactly when one of its media is."""
    now = func.now()
    return or_(
        and_(
            Media.relation_type == RelationType.Main,
            Media.aired_from >= now - text(f"interval '{SWEEP_RECENT_MAIN_YEARS} years'"),
        ),
        and_(Media.airing_status == AIRING_STATUS_NOT_YET_AIRED, Media.aired_from <= now),
    )


def _media_sweep_atoms(mf_alias) -> _MediaSweepAtoms:
    """Build the media-level sweep-tier atoms against the given
    MediaFreshness alias."""
    last_checked = func.coalesce(mf_alias.last_checked_at, Media.created_at)
    stable = func.coalesce(mf_alias.stable_check_count, 0)
    now = func.now()
    week_ago = now - text(f"interval '{SWEEP_WEEKLY_DAYS} days'")
    archival_cutoff = now - text(f"interval '{SWEEP_ARCHIVAL_AGE_YEARS} years'")
    archival = Media.aired_from < archival_cutoff

    return _MediaSweepAtoms(
        airing_now=Media.airing_status == AIRING_STATUS_CURRENTLY_AIRING,
        still_stabilizing=stable < SWEEP_STABILIZE_THRESHOLD,
        weekly_cycle=_on_weekly_cycle(),
        archival=archival,
        due_weekly=last_checked < week_ago,
        # ONE long-tail atom with a per-row window, rather than two mutually-
        # exclusive due-branches: each media is compared against the cutoff its own
        # cohort uses. That keeps the tiers independent predicates (a `not_(archival)`
        # narrowing on tier 4 would have to be kept in sync by hand, and forgetting
        # it makes the archival branch dead code), and it makes the NULL case fall
        # out for free — an undated media fails the WHEN and lands on the 90-day
        # ELSE, which is exactly what it should get.
        due_long_tail=last_checked < now - case(
            (archival, text(f"interval '{SWEEP_ARCHIVAL_DAYS} days'")),
            else_=text(f"interval '{SWEEP_LONG_TAIL_DAYS} days'"),
        ),
    )


def _anime_sweep_cte():
    """Every per-anime input the tier cascade needs, rolled up from media in ONE
    pass grouped by `media.anime_id`.

    It has to be one pre-aggregated pass rather than correlated subqueries per
    atom. `_tier_bucket` emits one `WHEN` per stabilize level, so a correlated
    `min_stable` appears in the compiled SQL once per level and Postgres plans
    that many independent SubPlans with no cross-node caching — each re-scanning
    that anime's media. The cost grows faster than the catalogue does, on a card
    that loads with every admin Overview.

    LEFT JOIN this to `Anime` and **do not coalesce the result**: a media-less
    anime gets no CTE row, so every atom reads NULL, every `WHEN` in the cascade
    is not-true, and it falls through to the `else_` (`long_cycle`) — which is
    what it should get. Coalescing `min_stable` to 0 would bucket it as
    `stabilizing_0` instead. The `coalesce` INSIDE the CTE is the different case
    of a media that simply has no freshness sidecar yet.
    """
    mf = aliased(MediaFreshness)
    return (
        select(
            Media.anime_id.label("anime_id"),
            func.bool_or(
                Media.airing_status == AIRING_STATUS_CURRENTLY_AIRING
            ).label("airing_now"),
            func.bool_or(_on_weekly_cycle()).label("weekly_cycle"),
            # MAX, not an EXISTS pair — see `_sweep_atoms`' archival note.
            func.max(Media.aired_from).label("newest_aired"),
            # The anime's least-settled member. While the anime is in the
            # stabilizing tier this is < threshold, so it maps onto exactly one
            # `stabilizing_<n>` bucket.
            func.min(func.coalesce(mf.stable_check_count, 0)).label("min_stable"),
        )
        .outerjoin(mf, mf.media_id == Media.id)
        .group_by(Media.anime_id)
        .cte("anime_sweep_facts")
    )


def _sweep_atoms(cte) -> _SweepAtoms:
    """Project `_anime_sweep_cte`'s rolled-up columns into the membership atoms
    `_tier_bucket` consumes."""
    archival_cutoff = func.now() - text(f"interval '{SWEEP_ARCHIVAL_AGE_YEARS} years'")
    # "The newest thing this franchise aired is older than the cutoff" — the ∀
    # quantifier, where airing_now / weekly_cycle are ∃. That's the same documented
    # rule ("an anime inherits its most-urgent media's tier"), not a special case:
    # those two are the FAST end of the cascade so any qualifying member wins,
    # while archival is the SLOW end so every member must qualify. A future editor
    # "fixing" this into a bool_or for symmetry would be wrong.
    #
    # MAX also drops the NULL hazard for free: it ignores NULLs, so an all-undated
    # anime yields `NULL < cutoff` → not true → long_cycle.
    return _SweepAtoms(
        airing_now=cte.c.airing_now,
        weekly_cycle=cte.c.weekly_cycle,
        archival=cte.c.newest_aired < archival_cutoff,
    )


def _anime_aggregate_columns() -> dict[str, Any]:
    """The per-anime aggregates the HAVING filters and the score sorts read."""
    return {
        "avg_score": weighted_mean_score_expr().label("avg_score"),
        "avg_scored_by": weighted_mean_votes_expr().label("avg_scored_by"),
        "total_episodes": func.sum(Media.episodes).label("total_episodes"),
        "total_watch_time": func.sum(Media.total_watch_time).label("total_watch_time"),
        "media_count": func.count(Media.id).label("media_count"),
    }


def _filtered_anime(stmt, filters: CatalogueSearchFilters, include_ids: set[int] | None, exclude_ids: set[int],
                    agg_columns: dict[str, Any]):
    """`stmt` over the anime the filters keep, grouped per anime: the WHERE filters (any
    media matching), the personal scope by anime id, then the HAVING filters (majority and
    range semantics) — never narrowing the media an anime's aggregates are taken over.

    GROUP BY the PK alone: Anime's own columns in the title match and the sort keys ride
    functional dependency on it, and the literal-first matches (`match_passes`), their
    distances and the other sort keys aggregate over the anime's media."""
    stmt = apply_anime_pre_filters(stmt.join(Media, Media.anime_id == Anime.id), filters)
    if include_ids is not None:
        stmt = stmt.where(Anime.id.in_(include_ids))
    if exclude_ids:
        stmt = stmt.where(Anime.id.not_in(exclude_ids))
    return apply_anime_having_filters(stmt.group_by(Anime.id), filters, agg_columns)


class AnimeDAO(MalIdDAO[Anime]):
    def __init__(self):
        super().__init__(Anime)

    @staticmethod
    def _anime_eager_options():
        """Shared eager-load options for anime with media, genres, and studios."""
        return [
            selectinload(Anime.media)
            .selectinload(Media.media_genre)
            .selectinload(MediaGenre.genre),
            selectinload(Anime.media)
            .selectinload(Media.media_studio)
            .selectinload(MediaStudio.studio),
        ]

    async def get_by_uuid_with_all_media(self, db: AsyncSession, uuid: UUID) -> Anime | None:
        """Fetch anime by UUID with all media eagerly loaded (including genres/studios per media)
        plus the completion sidecar (story-complete flag for the detail page)."""
        stmt = (
            select(Anime)
            .filter(Anime.uuid == uuid)
            .options(*self._anime_eager_options(), selectinload(Anime.completion))
        )
        result = await db.execute(stmt)
        return result.scalars().first()

    async def score_top_percent(self, db: AsyncSession, anime_id: int) -> int | None:
        """This anime's "Top N%" badge (`top_percent_ranking`). None when the anime has
        no scored media that `RELATION_SCORE_WEIGHTS` counts."""
        return (await top_percents(db, [anime_id], per_anime=True)).get(anime_id)

    async def get_by_media_mal_id_with_media(
        self, db: AsyncSession, media_mal_id: int,
    ) -> Anime | None:
        """Resolve a `Media.mal_id` back to its owning Anime, with
        `Anime.media` eager-loaded so callers (the orphan-side-story
        attach path in `scrape_dispatcher`) can read the parent's
        existing media set without a `lazy="raise"` fault."""
        stmt = (
            select(Anime)
            .join(Media, Media.anime_id == Anime.id)
            .where(Media.mal_id == media_mal_id)
            .options(selectinload(Anime.media))
        )
        return (await db.execute(stmt)).scalars().first()

    async def select_due_media_for_sweep(
        self, db: AsyncSession, limit: int,
    ) -> list[Media]:
        """Media due for the nightly update sweep, the airing tier first, then
        oldest-first.

        Selection is media-grained: the LIMIT bounds the number of
        /anime/{id}/full calls (the true 1-req/s MAL cost unit), and a
        still-airing umbrella's stable members are skipped instead of
        re-refreshed every night. Four tiers OR'd together, every atom a
        direct predicate on the media row + its MediaFreshness sidecar:
          1. This media is "Currently Airing" — always due.
          2. stable_check_count < 3 — burn the initial stability sampling.
          3. Last checked > SWEEP_WEEKLY_DAYS (7) ago AND this media is on the
             weekly cycle (`_on_weekly_cycle`).
          4. Last checked longer ago than this media's own long-tail window —
             SWEEP_LONG_TAIL_DAYS (90), or SWEEP_ARCHIVAL_DAYS (180) once it
             premiered over SWEEP_ARCHIVAL_AGE_YEARS ago and its MAL metadata has
             effectively frozen. One predicate, per-row window.

        Tier 1 additionally excludes media awaiting a delete decision; the
        reason is on the predicate.

        Eager-loads the parent Anime AND its FULL media set (+ anime
        freshness) because `reclassify_anime(anime)` and the relations
        probe read `anime.media`, and `lazy="raise"` is global. SQLAlchemy's
        identity map collapses the shared Anime instance across all of an
        anime's due-media rows, so the dispatcher can group by `anime.id`
        and get one Anime with one complete `.media` collection.
        """
        mf = aliased(MediaFreshness)
        atoms = _media_sweep_atoms(mf)
        # Gated on curation because nothing else can reach this tier: a media MAL already
        # 404'd keeps its stored status, and with no staleness term the freshness stamp has
        # nothing to move. Tier 1 only — the tiers below are what still pick the row up.
        airing_tier = and_(atoms.airing_now, Media.mal_id.notin_(awaiting_review_mal_ids()))

        # Nested loads for the parent's full media set — everything the
        # refresh loop, the reclassifier, and the probe touch, so nothing
        # trips lazy="raise". The due-media rows are a subset of that set and
        # resolve to the SAME identity-map instances, so loading these under
        # selectinload(Anime.media) populates them too — no separate top-level
        # child load needed (would double the M2M/edge hydration for the due
        # subset during the post-migration herd).
        media_child_loads = (
            selectinload(Media.freshness),
            selectinload(Media.relation_edges),
            selectinload(Media.media_genre).selectinload(MediaGenre.genre),
            selectinload(Media.media_studio).selectinload(MediaStudio.studio),
        )

        stmt = (
            select(Media)
            .outerjoin(mf, mf.media_id == Media.id)
            # DUE semantics: membership AND staleness, mirroring the old
            # anime-level cascade but per media. Tier 3 is the weekly cycle gated by
            # 7-day staleness; `due_long_tail` is the safety net, whose window is
            # 90 or 180 days depending on the media's own premiere age (see the atom).
            .where(or_(
                airing_tier,
                atoms.still_stabilizing,
                and_(atoms.due_weekly, atoms.weekly_cycle),
                atoms.due_long_tail,
            ))
            # Why the airing tier leads: docs/features/jobs.md#what-counts-as-due.
            # `nullsfirst()` puts never-checked media first within each group (a NULL
            # last_checked_at is maximum staleness). created_at / id tiebreaks keep
            # ordering deterministic, not accidental on PK.
            .order_by(
                airing_tier.desc().nulls_last(),
                mf.last_checked_at.asc().nullsfirst(),
                Media.created_at.asc(),
                Media.id.asc(),
            )
            .options(
                selectinload(Media.anime).options(
                    selectinload(Anime.freshness),
                    selectinload(Anime.media).options(*media_child_loads),
                ),
            )
            .limit(limit)
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    _TIER_BUCKETS: tuple[str, ...] = (
        "airing_now",
        "stabilizing",
        "weekly_cycle",
        "long_cycle",
        "archival_cycle",
    )

    @classmethod
    def _tier_bucket(cls, atoms, stable_expr) -> Any:
        """The shared priority-cascade label (airing_now > stabilizing >
        weekly_cycle > archival_cycle > long_cycle) for either grain's atoms —
        single source of truth so the anime + media count cards can't drift.

        `archival_cycle` must be an explicit branch BEFORE the `else_`, since
        `long_cycle` IS the else_ and an appended branch would never fire. It sits
        after `weekly_cycle` so a franchise with a recent main season still reads as
        weekly even when it also has decade-old members.

        The stabilizing tier is split into per-check sub-labels
        `stabilizing_<n>` (n = 0..SWEEP_STABILIZE_THRESHOLD-1) so the card can
        show the stabilization pipeline. `stable_expr` is the grain's
        stabilization counter: the media's own `stable_check_count` for the
        media grain, the MIN across an anime's media (its least-settled
        member) for the anime grain. `_count_by_tier` folds the sub-labels
        back into the `stabilizing` total + a per-check breakdown. Dynamic in
        the threshold — retuning SWEEP_STABILIZE_THRESHOLD reshapes the
        buckets with no other change.

        `stable_expr == n` for n < threshold IS the stabilizing condition (a
        graduated row sits at stable >= threshold and matches no sub-label),
        so no separate `still_stabilizing` guard is needed — and airing_now
        comes first in the cascade, so an airing-but-unstable row still lands
        under airing_now."""
        stabilizing_cases = [
            (stable_expr == n, f"stabilizing_{n}")
            for n in range(SWEEP_STABILIZE_THRESHOLD)
        ]
        return case(
            (atoms.airing_now, "airing_now"),
            *stabilizing_cases,
            (atoms.weekly_cycle, "weekly_cycle"),
            (atoms.archival, "archival_cycle"),
            else_="long_cycle",
        ).label("bucket")

    async def _count_by_tier(self, db: AsyncSession, stmt) -> dict[str, Any]:
        """Run a `(bucket, count)` GROUP BY statement and fold it into a
        zero-filled result: the 5 cycle-membership totals plus
        `stabilizing_by_check`, a {check_count: count} breakdown of the
        stabilizing bucket. The CASE emits `stabilizing_<n>` sub-labels which
        sum back into the `stabilizing` total, so absent buckets read 0.

        Contract: `stabilizing_by_check` ALWAYS carries exactly
        SWEEP_STABILIZE_THRESHOLD keys (0..threshold-1, zero-filled) — the
        SweepTiersCard derives the pipeline depth from the key count, so keep
        the breakdown dense even when a check bucket is empty."""
        counts: dict[str, Any] = dict.fromkeys(self._TIER_BUCKETS, 0)
        by_check = dict.fromkeys(range(SWEEP_STABILIZE_THRESHOLD), 0)
        for bucket_name, count in (await db.execute(stmt)).all():
            if bucket_name.startswith("stabilizing_"):
                by_check[int(bucket_name.removeprefix("stabilizing_"))] = count
                counts["stabilizing"] += count
            else:
                counts[bucket_name] = count
        counts["stabilizing_by_check"] = by_check
        return counts

    async def count_by_sweep_tier_priority(
        self, db: AsyncSession,
    ) -> dict[str, Any]:
        """Mutually-exclusive cycle-MEMBERSHIP bucket counts, one per
        `_TIER_BUCKETS` entry, in priority cascade: airing_now > stabilizing >
        weekly_cycle > archival_cycle > long_cycle.
        Sum equals total anime count. Powers the admin Overview
        tier-breakdown card.

        Membership atoms are roll-ups of the anime's MEDIA tiers (see
        `_SweepAtoms`), so this stays consistent with
        `count_media_by_sweep_tier_priority` — an anime inherits its
        most-urgent media's tier. `weekly_cycle` = has a media on the weekly
        cycle (no airing/stabilizing media); `long_cycle` = the else. The stabilizing
        total is further broken down per check count (see `_tier_bucket`).

        OUTER join to the facts CTE, un-coalesced, so a media-less anime falls
        through the whole cascade to `long_cycle` — see `_anime_sweep_cte`.
        """
        facts = _anime_sweep_cte()
        bucket = self._tier_bucket(_sweep_atoms(facts), facts.c.min_stable)
        stmt = (
            select(bucket, func.count(Anime.id))
            .select_from(Anime)
            .outerjoin(facts, facts.c.anime_id == Anime.id)
            .group_by(bucket)
        )
        return await self._count_by_tier(db, stmt)

    async def count_media_by_sweep_tier_priority(
        self, db: AsyncSession,
    ) -> dict[str, Any]:
        """Media-level analogue of `count_by_sweep_tier_priority` (v0.14.8):
        Mutually-exclusive cycle-MEMBERSHIP bucket counts in the same
        priority cascade, but per media. Sum equals total media count.
        Powers the media side of the admin Overview tier-breakdown toggle.

        Membership-only, same rationale as the anime version — the staleness
        atoms are excluded so a bucket doesn't empty itself when a sweep
        refreshes its members. `stabilizing` here is the media
        stable_check_count < SWEEP_STABILIZE_THRESHOLD bucket; `long_cycle`
        is the else (stable + not airing + not on the weekly cycle), refreshed
        only on the 90-day net. The stabilizing total
        is further broken down per check count (see `_tier_bucket`).
        """
        mf = aliased(MediaFreshness)
        stable = func.coalesce(mf.stable_check_count, 0)
        bucket = self._tier_bucket(_media_sweep_atoms(mf), stable)
        stmt = (
            select(bucket, func.count(Media.id))
            .outerjoin(mf, mf.media_id == Media.id)
            .group_by(bucket)
        )
        return await self._count_by_tier(db, stmt)

    async def list_recent(self, db: AsyncSession, limit: int = 10) -> list[Anime]:
        """Most-recently scraped anime, newest first. Powers the
        'recent additions' panel on /library/add."""
        stmt = (
            select(Anime)
            .order_by(*recency_order(Anime, "created_at"))
            .limit(limit)
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def search_anime_aggregated(
        self,
        db: AsyncSession,
        query: str,
        filters: CatalogueSearchFilters,
        search_type: SearchType,
        *,
        sort: SortKey,
        sort_dir: SortDir | None,
        name_language: NameLanguage,
        limit: int,
        user_id: int,
        include_ids: set[int] | None,
        exclude_ids: set[int],
    ) -> list[Anime]:
        """Anime search: aggregation query for filtering/ordering,
        then detail fetch for the matched anime.

        `include_ids` / `exclude_ids` scope it to the caller's personal filters, which
        the service resolves to anime ids.

        Returns Anime objects with eagerly loaded media/genres/studios, ordered by
        `sort`."""

        # --- Phase A: Aggregation query (for filtering + ordering only) ---
        agg_columns = _anime_aggregate_columns()
        avg_score, avg_scored_by = agg_columns["avg_score"], agg_columns["avg_scored_by"]
        stmt = _filtered_anime(select(Anime.id), filters, include_ids, exclude_ids, agg_columns)
        notes = bool(query) and search_type == SearchType.RATING_NOTES
        stmt, personal, tiebreak = personal_sort(stmt, sort, user_id, per_anime=True, ratings=notes)
        stmt = stmt.limit(limit)

        if query and search_type == SearchType.TITLE:
            # A title query selects in HAVING, not WHERE: narrowing the joined
            # media rows to the matching ones would rescope every aggregate above,
            # so an anime reached through a side-story title would rank and filter
            # on that side story alone. MAX is group-size invariant.
            title_match = func.greatest(
                title_match_score(query, Anime),
                func.max(title_match_score(query, Media)),
            ).label("title_match")
            stmt = stmt.add_columns(title_match)
            weighted = weighted_score_expr(avg_score, avg_scored_by)
            passes = title_match_passes(
                stmt.order_by(title_match.desc(), weighted.desc().nullslast(), Anime.id),
                title_match, having=True,
            )
        elif query and search_type == SearchType.DESCRIPTION:
            passes = description_passes(stmt, query, await generate_query_embedding(query), having=True)
        elif notes:
            passes = note_passes(stmt, query, await generate_query_embedding(query), user_id, having=True)
        else:
            passes = [stmt]

        order = sort_order(sort, sort_dir, name_language, query=query, having=True, personal=personal, tiebreak=tiebreak)
        anime_ids = await fetch_search_results(db, *passes, order=order)
        if not anime_ids:
            return []

        # --- Phase B: Detail fetch for matched anime ---
        detail_stmt = (
            select(Anime)
            .where(Anime.id.in_(anime_ids))
            .options(*self._anime_eager_options(), selectinload(Anime.completion))
        )
        detail_result = await db.execute(detail_stmt)
        anime_map = {a.id: a for a in detail_result.scalars().all()}

        # Preserve aggregation query ordering
        return [anime_map[aid] for aid in anime_ids if aid in anime_map]

    async def matching_anime_uuids(
        self,
        db: AsyncSession,
        filters: CatalogueSearchFilters,
        *,
        include_ids: set[int] | None,
        exclude_ids: set[int],
    ) -> list[UUID]:
        """Every anime the filters keep, in no order: the search's own filter phase."""
        stmt = _filtered_anime(select(Anime.uuid), filters, include_ids, exclude_ids, _anime_aggregate_columns())
        return list((await db.execute(stmt)).scalars())

    async def anime_ranks(
        self,
        db: AsyncSession,
        filters: CatalogueSearchFilters,
        *,
        include_ids: set[int] | None,
        exclude_ids: set[int],
        sort: SortKey,
        user_id: int,
    ) -> dict[UUID, int]:
        """Each anime the filters keep that `sort` has a value for, with its "Top N%" by it in
        the sort's own direction (`top_percent_of`): the ones it has none for are left out
        rather than ranked last, so they rank nothing."""
        sort = ranked_by(sort, "")
        stmt = _filtered_anime(select(Anime.uuid), filters, include_ids, exclude_ids, _anime_aggregate_columns())
        stmt, personal, _ = personal_sort(stmt, sort, user_id, per_anime=True)
        # The name language orders by title alone, which ranks nothing a caller would show.
        key = sort_key(sort, NameLanguage.romaji, having=True, personal=personal)
        top = top_percent_of(key, ascending=sort in ASCENDING_SORTS)
        return dict((await db.execute(stmt.add_columns(top).having(key.is_not(None)))).tuples().all())
