"""user_scrape + update_sweep dispatchers (the catalog-mutation pair).

The user_scrape dispatcher fetches the chosen anime + its relations from MAL
and persists them. Progress updates come from a ProgressReporter that opens
its own short-lived session per write, so the navbar bell can poll progress
without waiting for the dispatcher's main transaction to commit.

The update_sweep dispatcher refreshes existing catalog rows: tier-select the
due *media* (v0.14.8 — media-level, not whole anime), group them by parent
anime, re-fetch each due media via /anime/{id} (fields + bundled
related_anime), diff the volatile fields, and advance the per-media
stability counter. Per-anime commit
boundary so a crash mid-sweep preserves the already-refreshed rows.

The seasonal_sweep dispatcher lives in its own module
(seasonal_sweep_dispatcher.py) — it doesn't touch any of this file's
helpers and is purely a discovery pass that hands off to user_scrape.
"""

import logging
import math
from datetime import UTC, date, datetime, timedelta
from typing import NamedTuple

import httpx
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.daos.anime_dao import SWEEP_STABILIZE_THRESHOLD, AnimeDAO
from app.daos.genre_dao import GenreDAO
from app.daos.media_dao import MediaDAO
from app.daos.media_unwanted_dao import MediaUnwantedDAO
from app.daos.studio_dao import StudioDAO
from app.exceptions import (
    AnimeFilteredOutError,
    AnimeNotFoundError,
    MainMediaNotFoundError,
    MalIdNotFoundError,
    TransientUpstreamError,
)
from app.models.anime import Anime
from app.models.anime_freshness import AnimeFreshness
from app.models.genre import Genre
from app.models.job import Job
from app.models.media import (
    AIRING_STATUS_CURRENTLY_AIRING,
    AIRING_STATUS_NOT_YET_AIRED,
    Media,
    MediaType,
    RelationType,
    SeasonType,
)
from app.models.media_freshness import MediaFreshness
from app.models.media_genre import MediaGenre
from app.models.media_relation_edges import MediaRelationEdges
from app.models.media_studio import MediaStudio
from app.models.studio import Studio
from app.schemas.search_schema import AttachToExistingAction
from app.services import delete_candidate_service, galaxy_service
from app.services.anime_relation_service import (
    ReclassifyDiff,
    reclassify_anime,
    umbrella_diff_to_log_entry,
)
from app.services.job_worker import ERROR_CATEGORY_UPSTREAM_OUTAGE, classify_error
from app.services.mal_scraper import (
    _TRANSLATED_COLUMNS,
    MalScraper,
    is_hentai,
    parse_mal_date,
    parse_relation_edges,
    unknown_mal_codes,
)
from app.services.merge_detection_service import (
    detect_merge_candidates,
    find_cross_anime_relation_pairs,
)
from app.services.progress_reporter import ProgressReporter
from app.services.relation_classifier import classify_and_stamp
from app.services.save_service import attach_search_result_to_anime, save_search_results
from app.services.search_service import handle_search_mal_api_results
from app.services.spoiler_service import refresh_spoiler_cache_for_anime_ids
from app.services.unwanted_media_service import create_unwanted_media
from app.services.vector_embedding_service import regenerate_media_embedding

logger = logging.getLogger(__name__)

# Counter ceiling for both the anime probe counter and the per-media
# refresh counter — tiered selection only checks the small stabilize
# threshold (< SWEEP_STABILIZE_THRESHOLD), but capping the value keeps the integer bounded and
# avoids accumulating noise across years of sweeps.
_STABLE_COUNT_CAP = 99


class RefreshResult(NamedTuple):
    volatile_changed: bool  # gates stability-counter reset
    raw_payloads: dict[int, dict]
    is_currently_airing: bool
    # Full ReclassifyDiff (or None if nothing drifted) — bool umbrella-
    # drift is derivable from this, so the NamedTuple doesn't carry both.
    umbrella_diff: ReclassifyDiff | None
    # Per-media diff entries already annotated with anime context so the
    # dispatcher just extends its log — no post-hoc mutation needed.
    media_changes: list[dict]
    # Media MAL 404'd during this refresh: deleted upstream, so already
    # stamped + queued for review inside the savepoint. Reporting only —
    # the dispatcher logs them and discounts them from the refresh
    # counters, it does not act on them. Same annotated-dict convention as
    # `media_changes`; see the 404 branch in `_refresh_one_anime`.
    gone_upstream: list[dict]


class Step1Failure(NamedTuple):
    """A step-1 refresh that raised and was skipped. Surfaced (instead of
    a bare None) so the sweep can count it and record which anime + why in
    `result_summary.step1_failures` — without this the failures were
    swallowed and a sweep could silently drop half its workload while still
    reporting `succeeded`."""
    anime_uuid: str
    title: str
    # name_eng / name_jap alongside the romaji title so the detail page can
    # render the failure in the admin's settings name language (resolveTitle
    # falls back to romaji when these are null).
    name_eng: str | None
    name_jap: str | None
    error_category: str | None
    error_message: str


class ProbeFailure(NamedTuple):
    """A step-2 relations probe that raised and was skipped (v0.14.8).
    Symmetric to `Step1Failure`: surfaced instead of a bare None so the
    sweep records which anime failed the probe + why in
    `result_summary.probe_failures` — previously `probe_failed` was only a
    bare counter with no per-anime drill-down. The field-diff work from
    step 1 is preserved and AnimeFreshness is left unchanged, so the next
    sweep re-selects this anime and retries the probe."""
    anime_uuid: str
    title: str
    name_eng: str | None
    name_jap: str | None
    error_category: str | None
    error_message: str


class HentaiRemoval(NamedTuple):
    """A sweep-refreshed anime whose MAL record now flags Hentai (genre tag or
    Rx rating). The fresh-scrape BFS already blacklists hentai, but the sweep
    path otherwise had no equivalent, so a title that flipped after it was
    scraped lingered in the catalog (only logged as an unknown genre tag).
    The sweep now deletes the whole anime (a hentai member means the franchise
    is hentai) and blacklists every one of its media mal_ids so a later
    probe/search can't re-add it. Surfaced (like Step1Failure) so the removal
    lands in `result_summary.hentai_removed` for the admin to see."""
    anime_uuid: str
    title: str
    name_eng: str | None
    name_jap: str | None
    mal_ids: list[int]


# Diff classification for the genre/studio drift detector. Both kinds
# of drift now auto-apply (removals + known additions; unknown genre
# additions are skipped and reported for seeder review, unknown studio
# names auto-create new Studio rows). The result_summary tracks the
# outcome so admins can audit + roll back from the per-job log.
_DRIFT_APPLIED = "applied"
_DRIFT_APPLIED_WITH_UNKNOWNS = "applied_with_unknowns"  # genre only

# Stability threshold for the (score, scored_by) pair, expressed as the
# absolute change in the weighted score `score * log10(scored_by + 1)`.
# Without this, a single new vote on a million-vote anime (One Piece etc.)
# would reset the counter every night and the show would never stabilize.
# 0.05 is calibrated so a +0.01 score shift at >100k votes counts as a
# real change, while pure vote-count drift on popular anime is treated as
# noise. See compound-doc / commit message for the magnitude analysis.
_SCORE_STABILITY_THRESHOLD = 0.05

# Probe-cadence floor (v0.14.8): re-probe an anime's relations at most once
# per this window even though media-level selection can re-touch the anime
# on consecutive nights as its members drain. Sibling of the selection
# thresholds (SWEEP_STABILIZE_THRESHOLD / SWEEP_LONG_TAIL_DAYS) but lives
# here because the floor is a dispatcher probe-gate concern, not selection.
PROBE_CADENCE_DAYS = 7


async def user_scrape_dispatcher(session: AsyncSession, job: Job) -> dict:
    """BFS everything matching the query and save all results.

    payload: {"query": str, "mal_id": int | None}. The 3-candidate search
    is for query imprecision, not user choice — connected candidates dedupe
    through the shared visited set in search_title; unconnected ones each
    become their own anime row. When `mal_id` is set (seasonal sweep
    children), the BFS skips the fuzzy q= lookup and seeds from that id
    directly so unrelated top-3 matches don't slip into the catalog.
    """
    payload = job.payload or {}
    query = payload.get("query")
    seed_mal_id = payload.get("mal_id")
    if not query and seed_mal_id is None:
        raise ValueError(
            f"user_scrape payload must include query or mal_id, got {payload!r}",
        )

    # Blacklist gate, BEFORE the BFS. `mal_scraper.search_title` subtracts the
    # seed from its excluded-ids set (the seed has to be fetchable or a seeded
    # scrape could never start), so the BFS itself will happily fetch and save a
    # blacklisted id. The content gates downstream only catch the ones with a
    # content reason — Hentai, Music, PV — so anything blacklisted by admin
    # curation would sail straight back into the catalogue.
    #
    # The postmortem at the bottom of this function runs the same lookup, but
    # it cannot replace this one: it only fires when the BFS produced nothing,
    # and an admin-blacklisted entry is otherwise ordinary content that the BFS
    # would happily save. The two cover different moments — this one a mal_id
    # blacklisted before the run, that one a mal_id the BFS blacklisted during
    # it.
    if seed_mal_id is not None:
        unwanted = await MediaUnwantedDAO().get_by_mal_id(session, seed_mal_id)
        if unwanted is not None:
            raise AnimeFilteredOutError(unwanted.title, unwanted.reason)

    progress = ProgressReporter(job.id)

    await progress.update(stage="Fetching", force=True)
    extended = await handle_search_mal_api_results(
        db=session, query=query, progress=progress, seed_mal_id=seed_mal_id,
    )
    results = extended.search_result_db_list
    attach_actions = extended.attach_actions

    # Two parallel write paths:
    #  - save_search_results: graphs WITH a main story → new Anime rows
    #  - attach_actions: orphan-side-story graphs whose single cross-link
    #    resolves to an existing Anime → new Media rows attached under
    #    that parent (same primitive the 7c freshness probe uses)
    media_count = sum(len(r.unconnected_media_list) for r in results)
    if results:
        await progress.update(
            stage="Saving", items_total=media_count, items_done=0, force=True,
        )
        await save_search_results(session, results, progress=progress)

    attached_count = 0
    if attach_actions:
        await progress.update(stage="Attaching", force=True)
        attached_count = await _route_attach_actions(session, attach_actions)

    if not results and not attached_count:
        # Empty BFS result + no attach happened. The distinct causes are worth
        # surfacing — the cron path's error_message is the only post-mortem
        # record (system jobs don't appear in the bell), so distinguishing them
        # saves the next admin from wondering whether MAL is broken, dropping a
        # PV, or returning a malformed graph.
        #
        if seed_mal_id is not None:
            # Still needed despite the pre-BFS gate above, and for a different
            # case: that gate catches a mal_id blacklisted BEFORE this run,
            # while this catches one the BFS itself just blacklisted, having
            # fetched the seed and classified it as Music/PV/CM/Hentai. The row
            # did not exist when the gate ran.
            unwanted = await MediaUnwantedDAO().get_by_mal_id(session, seed_mal_id)
            if unwanted is not None:
                raise AnimeFilteredOutError(unwanted.title, unwanted.reason)
            # Seed found but graph had no main story AND no attachable
            # single cross-link — typically a multi-parent ambiguity or
            # a fully-orphaned side-story the BFS couldn't anchor.
            raise MainMediaNotFoundError([(query or f"mal_id={seed_mal_id}", "?")])
        # Reached only when seed_mal_id is None (handled above).
        # `query` is guaranteed truthy here — the dispatcher entry-check
        # raises ValueError when both are missing.
        assert query is not None
        raise AnimeNotFoundError(query)

    # "Done" while the row is still status='running' is brief — the worker
    # flips to succeeded immediately after this dispatcher returns. Showing
    # it gives the user a clean terminal label instead of a stuck "Saving".
    await progress.update(stage="Done", items_done=media_count, force=True)

    return {
        "anime_count": len(results),
        "media_count": media_count,
        "attached_count": attached_count,
    }


async def _route_attach_actions(
    session: AsyncSession, attach_actions: list[AttachToExistingAction],
) -> int:
    """Look up each attach action's parent Anime via Media.mal_id and
    call `attach_search_result_to_anime` to materialize the orphan
    graph's media under that parent. Returns total Media rows attached.

    The lookup goes through Media.mal_id because the cross-link signal
    carries the *media* mal_id (any media in the parent franchise; not
    necessarily the parent anime's primary mal_id)."""
    anime_dao = AnimeDAO()
    attached_total = 0
    for action in attach_actions:
        parent = await anime_dao.get_by_media_mal_id_with_media(
            session, action.target_mal_id,
        )
        if parent is None:
            # Race: cross-link mal_id was in catalog at BFS time but
            # disappeared before we got here (merge candidate completed,
            # delete, etc.). Log and skip; next sweep will re-evaluate.
            logger.warning(
                "Attach target mal_id=%s no longer in catalog; skipping",
                action.target_mal_id,
            )
            continue
        attached_total += await attach_search_result_to_anime(
            session, parent, action.related_anime_graph, action.all_info,
            edges=action.edges,
        )
    return attached_total


async def update_sweep_dispatcher(session: AsyncSession, job: Job) -> dict:
    """Media-level sweep (v0.14.8): select the individual media that are
    due (not whole anime), group them by parent anime, and refresh only
    the due members. A still-airing umbrella's stable old media are left
    alone instead of re-fetched every night.

    Two commits per anime: step 1 (field-diff + MediaFreshness) is always
    durable; step 2 (probe + AnimeFreshness) only commits on success. A
    probe failure leaves AnimeFreshness untouched so the tier query
    re-selects on the next sweep — without that split, a transient MAL
    outage during BFS would silently lose the announcement window."""
    progress = ProgressReporter(job.id)
    await progress.update(stage="Selecting", force=True)

    due_media = await AnimeDAO().select_due_media_for_sweep(
        session, limit=settings.JOBS_SWEEP_MAX_PER_RUN,
    )
    # Group due media under their parent anime, preserving the selection's
    # order (`select_due_media_for_sweep`) for each anime's first appearance so
    # commit + progress order stays stable. The identity map shares one Anime
    # instance across its due-media rows, so `anime.media` is the full set.
    by_anime: dict[int, tuple[Anime, list[Media]]] = {}
    for media in due_media:
        by_anime.setdefault(media.anime.id, (media.anime, []))[1].append(media)
    # Progress is media-grained: items_total is the due-media workload (the
    # real MAL-call/time unit), items_done tracks refreshed media. Commits
    # happen per anime, so the bar advances in per-anime chunks. The
    # items_done < items_total gap at the end is exactly the media that were
    # selected but never refreshed (surfaced on the detail page).
    total = len(due_media)
    await progress.update(
        stage="Refreshing", items_total=total, items_done=0, force=True,
    )

    # AsyncSession is not concurrency-safe; these queries share `session`.
    media_ids = await MediaDAO().get_all_mal_ids(session)
    anime_ids = await AnimeDAO().get_all_mal_ids(session)
    unwanted_ids = await MediaUnwantedDAO().get_all_mal_ids(session)
    exclusions: set[int] = set(media_ids) | set(anime_ids) | set(unwanted_ids)

    anime_touched = 0  # distinct anime with >=1 media refreshed + committed
    media_refreshed = 0  # individual media successfully refreshed
    # Media belonging to a touched anime NOT refreshed this run — almost
    # always already-fresh siblings (the work the media-level conversion
    # avoids vs the old whole-anime refresh); at the cap boundary a few may
    # be due-but-deferred to the next sweep. Free to compute (both lengths
    # are already in memory). Observability only.
    media_skipped_fresh = 0
    media_with_dynamic_changes = 0
    media_with_static_changes = 0
    umbrella_reclassed = 0
    probe_succeeded = 0
    probe_failed = 0
    # Anime selected but skipped because step 1 raised (a MAL outage, a bad
    # response). Counted + listed in result_summary so a sweep that drops a
    # chunk of its workload is visible instead of reading as fully clean.
    step1_failed = 0
    step1_failures: list[dict] = []
    # Circuit breaker: consecutive step-1 failures categorized as an upstream
    # outage. Reset on any successful refresh; a total MAL outage climbs it to
    # the threshold on the first anime and aborts the whole sweep (below)
    # instead of paying the full retry budget for every selected media.
    consecutive_upstream_failures = 0
    # Symmetric to step1_failures: anime whose step-2 probe raised.
    probe_failures: list[dict] = []
    # Anime deleted mid-sweep because MAL flipped them to Hentai (genre or Rx
    # rating). Each entry: {anime_uuid, title, name_eng, name_jap, mal_ids}.
    # The mal_ids were blacklisted so they can't be re-added.
    hentai_removed_log: list[dict] = []
    # Delete candidates raised this run, across both detectors (a MAL 404 mid-
    # sweep, and the low-signal pass at the end). Surfaced as a counter so the
    # Jobs Log can tint the row — nothing is deleted here, the admin decides.
    delete_candidates_raised = 0
    # Media MAL 404'd mid-sweep. Each entry carries its own + its parent
    # anime's identity so the detail page can list them without a round trip.
    gone_upstream_log: list[dict] = []
    # Track which existing anime had new media attached so we can re-run
    # merge detection on them at sweep end — a tier-3 anime whose probe
    # pulled in a new sibling franchise (Vigilante-shape) may now bridge
    # to a third anime in the catalog via relation_link, and the save-time
    # detector never sees it because the attach path bypasses
    # save_search_results.
    probe_attached_anime_ids: list[int] = []
    # v6 result_summary: the auditable list behind probe_attached_anime_count
    # — one {anime_uuid, title, media: [{media_uuid, title}, ...]} per anime
    # the probe attached media to, so the detail page can link each new media
    # back to its source anime. `probe_attached_media_count` is the media-grained
    # total (the Jobs Log surfaces it; the count cell stays anime-grained).
    probe_attached_anime: list[dict] = []
    probe_attached_media_count = 0
    # Step 1 rewrites MediaRelationEdges from the /full payload, so a
    # refresh alone (no new media) can surface a fresh relation_link
    # signal. Broader scope than probe-attached.
    sidecar_touched_anime_ids: list[int] = []
    # v2+ result_summary: every changed media row + every umbrella drift,
    # carrying old → new for each touched field. The detail page renders
    # off this; the Jobs Log row counts off `counters` below.
    media_changes_log: list[dict] = []
    anime_umbrella_changes_log: list[dict] = []
    # Post-loop soft-warn state, initialized up front so the circuit-breaker
    # abort (mid-loop) can build the SAME-shaped summary as the normal return.
    # The post-loop blocks reassign these; at abort they stay at these
    # defaults — correct, because merge detection / spoiler recompute / orphan
    # cleanup simply never ran, they didn't fail.
    merge_detect_failed = False
    cache_recompute_failed = False
    orphaned_studios_removed = 0

    def build_result_summary() -> dict:
        """Assemble the result_summary from the loop accumulators (read via
        closure). Called at the normal end-of-sweep return AND at the circuit-
        breaker abort, so a failed sweep still carries the media_refreshed
        counters + the per-anime failure list the detail page renders instead
        of only the header error banner. `JOB_KIND_VERSIONS` in
        `core/job_versions.py` records which shape each version writes."""
        return {
            # v5 (v0.14.8): counters go media-grained. `media_refreshed` is the
            # headline workload (individual media touched); `anime_touched` is
            # the umbrella count that `anime_refreshed` used to give;
            # `media_skipped_fresh` quantifies the work the media-level
            # selection avoided. The anime_with_dynamic/static pair was dropped
            # (an anime is no longer the work unit).
            "counters": {
                "media_refreshed": media_refreshed,
                "anime_touched": anime_touched,
                "media_skipped_fresh": media_skipped_fresh,
                "media_with_dynamic_changes": media_with_dynamic_changes,
                "media_with_static_changes": media_with_static_changes,
                "umbrella_reclassed": umbrella_reclassed,
                "probe_succeeded": probe_succeeded,
                "probe_failed": probe_failed,
                "probe_attached_anime_count": len(probe_attached_anime_ids),
                "probe_attached_media_count": probe_attached_media_count,
                "orphaned_studios_removed": orphaned_studios_removed,
                "step1_failed": step1_failed,
                # v7 (v0.14.14): anime deleted for flipping to Hentai.
                "hentai_removed_count": len(hentai_removed_log),
                # v8: delete candidates raised this run across both detectors.
                # Nothing was deleted — this is a queue depth the admin has to
                # act on, which is why the Jobs Log tints the row for it.
                "delete_candidates_raised": delete_candidates_raised,
            },
            "media_changes": media_changes_log,
            "anime_umbrella_changes": anime_umbrella_changes_log,
            # v6: per-anime list of media the step-2 relations probe attached
            # this run — {anime_uuid, title, media: [{media_uuid, title}, ...]}.
            # Backs the detail page's "Attached via probe" review card.
            "probe_attached_anime": probe_attached_anime,
            # Per-anime step-1 refresh failures: {anime_uuid, title,
            # error_category, error_message}. Lets the detail page show exactly
            # which shows were skipped and whether it was an MAL outage.
            "step1_failures": step1_failures,
            # Per-anime step-2 probe failures, same shape as step1_failures.
            "probe_failures": probe_failures,
            # v7 (v0.14.14): anime removed this sweep for flipping to Hentai —
            # {anime_uuid, title, name_eng, name_jap, mal_ids}. The detail page
            # lists them; the Jobs Log surfaces the count.
            "hentai_removed": hentai_removed_log,
            # Media MAL 404'd this sweep — deleted upstream, so stamped and
            # queued for the admin rather than retried.
            "gone_upstream": gone_upstream_log,
            # Deduplicated across every media in this sweep. The Jobs Log
            # tints rows when this is non-empty so the admin can spot which
            # sweeps need a seeder update without drilling into details.
            "unknown_genre_tags": sorted({
                tag
                for entry in media_changes_log
                for tag in (entry.get("genre_drift") or {}).get("unknown_tags") or []
            }),
            # The same signal for the translated columns, as "column: code",
            # off the per-media rows. Tints the row like the above.
            "unknown_mal_values": sorted({
                f"{row['field']}: {row['new']}"
                for entry in media_changes_log
                for row in entry.get("unknown_mal_values") or []
            }),
            "merge_detect_failed": merge_detect_failed,
            "cache_recompute_failed": cache_recompute_failed,
        }

    async with MalScraper() as scraper:
        for anime, media_to_refresh in by_anime.values():
            step1 = await _try_step1_refresh(
                session, anime, media_to_refresh, scraper,
            )
            if isinstance(step1, Step1Failure):
                # Step 1 rolled back — these media weren't refreshed, so they
                # don't advance items_done (progress = refreshed media). The
                # gap surfaces the dropped workload on the detail page.
                step1_failed += 1
                step1_failures.append(step1._asdict())
                await progress.update(items_done=media_refreshed)
                # Circuit breaker: a run of upstream failures means MAL is down,
                # not that one row is bad. Bail before burning the retry budget
                # on every remaining anime (~30s–11min each) while maintenance
                # is held — raising fails the job (retryable) and clears the
                # maintenance flag at once instead of hours later. A non-upstream
                # failure neither trips nor resets the breaker.
                if step1.error_category == ERROR_CATEGORY_UPSTREAM_OUTAGE:
                    consecutive_upstream_failures += 1
                    if (
                        consecutive_upstream_failures
                        >= settings.JOBS_SWEEP_ABORT_AFTER_CONSECUTIVE_FAILURES
                    ):
                        # Carry the stats gathered so far so the failed job's
                        # detail page still shows the refreshed counters + the
                        # per-anime failure list (the 504s) — same shape a
                        # partially-successful sweep returns. job_worker seeds
                        # result_summary from this before marking the job failed.
                        raise TransientUpstreamError(
                            f"update_sweep after {consecutive_upstream_failures} "
                            "consecutive upstream failures — MAL appears to be "
                            "unavailable",
                            partial_summary=build_result_summary(),
                        )
                continue

            if isinstance(step1, HentaiRemoval):
                # The anime was deleted + blacklisted + committed inside
                # _try_step1_refresh. MAL was reachable (we read the payload),
                # so reset the breaker; then just record it — no probe, no
                # freshness advance, not counted as refreshed (the row is gone).
                consecutive_upstream_failures = 0
                hentai_removed_log.append(step1._asdict())
                await progress.update(items_done=media_refreshed)
                continue

            # A successful refresh means MAL is reachable — reset the breaker.
            consecutive_upstream_failures = 0

            # Step 1 committed durably inside _try_step1_refresh, so account
            # for its refresh work NOW — independent of the probe outcome. A
            # later probe failure leaves these media refreshed (MediaFreshness
            # already advanced); they won't re-refresh next sweep, so dropping
            # them from the counters would undercount real work.
            sidecar_touched_anime_ids.append(anime.id)
            # Media MAL 404'd were checked but not refreshed, so they widen the
            # progress gap rather than the counters — and an anime whose every
            # due media died did no work at all.
            refreshed_here = len(media_to_refresh) - len(step1.gone_upstream)
            if refreshed_here:
                anime_touched += 1
            media_refreshed += refreshed_here
            media_skipped_fresh += len(anime.media) - len(media_to_refresh)
            gone_upstream_log.extend(step1.gone_upstream)
            # Off the flag, not the list length: a re-404 of a mal_id an admin
            # already dismissed raises nothing, and this counter is what tints
            # the Jobs Log row.
            delete_candidates_raised += sum(
                entry["candidate_raised"] for entry in step1.gone_upstream
            )
            for entry in step1.media_changes:
                media_changes_log.append(entry)
                if entry["dynamic"]:
                    media_with_dynamic_changes += 1
                if entry["static"]:
                    media_with_static_changes += 1
            if step1.umbrella_diff and step1.umbrella_diff["umbrella_drifted"]:
                umbrella_reclassed += 1
                anime_umbrella_changes_log.append(
                    umbrella_diff_to_log_entry(anime, step1.umbrella_diff),
                )

            if _qualifies_for_relations_probe(anime, step1.is_currently_airing):
                await progress.update(stage="Probing relations")
                probe_added = await _try_step2_probe(
                    session, anime, step1.raw_payloads, exclusions, scraper,
                )
                if isinstance(probe_added, ProbeFailure):
                    # Step-1 refresh stays committed; only AnimeFreshness is
                    # left unadvanced so the next sweep re-probes this anime.
                    probe_failed += 1
                    probe_failures.append(probe_added._asdict())
                    await progress.update(items_done=media_refreshed)
                    continue
                if probe_added:
                    probe_attached_anime_ids.append(anime.id)
                    # Capture uuid/title before the per-anime commit below
                    # expires the ORM attrs (same discipline as the failure
                    # lists). The media dicts were already captured as plain
                    # strings inside the probe's savepoint.
                    probe_attached_anime.append({
                        "anime_uuid": str(anime.uuid),
                        "title": anime.title,
                        "name_eng": anime.name_eng,
                        "name_jap": anime.name_jap,
                        "media": probe_added,
                    })
                    probe_attached_media_count += len(probe_added)
                probe_succeeded += 1

            _advance_anime_freshness(
                anime, step1.volatile_changed, step1.is_currently_airing,
            )
            await session.commit()
            await progress.update(items_done=media_refreshed)

    # Re-run merge detection at sweep end: title_studio/title_desc against
    # probe-attached anime (mirrors save-time detection that the attach
    # path bypasses), plus relation_link from sidecars across the broader
    # sidecar-touched scope. Coalesced into one call so the spoiler refresh
    # + merge detection share the maintenance window. Per-anime catalog
    # work has already committed, so a detection failure shouldn't fail
    # the whole sweep — soft-warn into result_summary.
    cross_link_pairs: list[tuple[int, int]] = []
    if sidecar_touched_anime_ids:
        try:
            cross_link_pairs = await find_cross_anime_relation_pairs(
                session, scope_anime_ids=sidecar_touched_anime_ids,
            )
        except Exception:
            logger.exception("Post-sweep cross-link query failed")
            merge_detect_failed = True
            # Symmetry with the merge-detection + orphan-cleanup soft-warn
            # blocks below: a failed SELECT marks the session pending-rollback,
            # so clear it here instead of relying on a downstream block to.
            await session.rollback()
    if probe_attached_anime_ids or cross_link_pairs:
        try:
            await detect_merge_candidates(
                session,
                new_anime_ids=probe_attached_anime_ids,
                cross_link_pairs=cross_link_pairs,
            )
            await session.commit()
        except Exception:
            logger.exception("Post-sweep merge detection failed")
            merge_detect_failed = True
            await session.rollback()

    if probe_attached_anime_ids:
        # Only the probe-attach path adds media in a sweep (step 1 never
        # creates rows), so the recompute is scoped to exactly those anime.
        # Per-batch recomputes inside the probe loop would multiply the
        # per-user spoiler-cache cost by anime-count.
        # The per-anime catalog work already committed by this point, so a
        # cache failure here shouldn't mark the whole sweep failed in the bell
        # — surface it as a soft warning on the success summary instead.
        try:
            await refresh_spoiler_cache_for_anime_ids(session, probe_attached_anime_ids)
        except Exception:
            logger.exception("Spoiler cache recompute failed after sweep")
            cache_recompute_failed = True
            # Same reason as the cross-link block above: a failed statement marks
            # the session pending-rollback, and the low-signal pass immediately
            # below would inherit it and be logged as its own failure.
            await session.rollback()

    # Low-signal detection, coalesced at sweep end like merge detection above:
    # it is one catalogue-wide query with no MAL calls, and the sweep is the
    # only thing that changes what it would find (a refresh can move a media
    # over or under the vote floor). Soft-warn — the catalogue work has already
    # committed, and a detection failure must not fail an otherwise-clean sweep.
    try:
        low_signal_raised = await delete_candidate_service.detect_low_signal_candidates(
            session
        )
        await session.commit()
        # After the commit: a rolled-back insert must not be counted.
        delete_candidates_raised += low_signal_raised
    except Exception:
        logger.exception("Post-sweep low-signal delete detection failed")
        await session.rollback()

    # Coalesced at sweep end: the relaxed drift policy applies studio
    # removals per-anime above, any of which can strand a Studio row with
    # no media links. One DELETE here keeps the taxonomy self-cleaning each
    # night instead of letting corrected-typo studios accumulate forever.
    # Soft-warn like the blocks above — the per-anime catalog work has
    # already committed, so an orphan-cleanup failure shouldn't fail the sweep.
    try:
        orphaned_studios_removed = await StudioDAO().delete_orphaned(session)
        await session.commit()
    except Exception:
        logger.exception("Post-sweep orphaned-studio cleanup failed")
        await session.rollback()

    # Anime with no star yet join the galaxy map, all in one child process.
    # Soft-warn like the blocks above.
    try:
        await galaxy_service.place_unplaced(session)
    except Exception:
        logger.exception("Post-sweep galaxy placement failed")
        await session.rollback()

    await progress.update(stage="Done", items_done=media_refreshed, force=True)
    return build_result_summary()


async def _try_step1_refresh(
    session: AsyncSession,
    anime: Anime,
    media_to_refresh: list[Media],
    scraper: MalScraper,
) -> RefreshResult | HentaiRemoval | Step1Failure:
    """Step 1 wrapper: refresh the due media + commit, or rollback +
    Step1Failure. A hentai flip returns a HentaiRemoval marker (the anime is
    deleted + blacklisted inside the savepoint, committed here alongside a
    normal refresh). Always commits durably so a worker crash later in the
    sweep can't take the field-diff work down with it, and a single bad
    MAL response fails *that* anime only without aborting the loop.
    Returns a `Step1Failure` (not None) so the dispatcher can record which
    anime was skipped and why in `result_summary.step1_failures`. The
    failure unit stays per-anime (one savepoint over its due media) — the
    counter is media-grained but a raising media still rolls back its
    siblings' refresh in this savepoint. A 404 never reaches here; it is
    handled inside the loop.

    Uses SAVEPOINT (`begin_nested`) instead of session-level rollback —
    `session.rollback()` would expire every eager-loaded instance the
    outer `select_due_media_for_sweep` query preloaded, and the next
    anime's `media` / `relation_edges` access would then trip
    `lazy="raise"` and abort the whole sweep. Identifiers captured
    pre-savepoint so the logger never touches an attribute the rollback
    path might have expired (same MissingGreenlet trap that hit
    relation_backfiller).
    """
    anime_id_for_log = anime.id
    anime_uuid_for_log = str(anime.uuid)
    anime_title_for_log = anime.title
    anime_name_eng_for_log = anime.name_eng
    anime_name_jap_for_log = anime.name_jap
    try:
        async with session.begin_nested():
            result = await _refresh_one_anime(
                session, anime, media_to_refresh, scraper,
            )
        await session.commit()
        return result
    except Exception as exc:
        logger.exception(
            "Sweep failed to refresh anime %s (%s); skipping",
            anime_id_for_log, anime_title_for_log,
        )
        return Step1Failure(
            anime_uuid=anime_uuid_for_log,
            title=anime_title_for_log,
            name_eng=anime_name_eng_for_log,
            name_jap=anime_name_jap_for_log,
            error_category=classify_error(exc),
            # str(exc) is empty for some httpx errors — fall back to the
            # class name so the log row is never blank. Truncate: a sustained
            # MAL outage fails every selected anime, and some httpx/SQLAlchemy
            # reprs are multi-KB — capped so up to JOBS_SWEEP_MAX_PER_RUN of
            # them can't bloat the single result_summary JSONB row.
            error_message=(str(exc) or exc.__class__.__name__)[:500],
        )


async def _try_step2_probe(
    session: AsyncSession,
    anime: Anime,
    raw_payloads: dict[int, dict],
    exclusions: set[int],
    scraper: MalScraper,
) -> list[dict] | ProbeFailure:
    """Step 2 wrapper: relations probe + return the list of attached media
    ({"media_uuid", "title", "name_eng", "name_jap"} dicts; empty when none landed),
    or a `ProbeFailure` (savepoint-rolls-back, leaves AnimeFreshness
    untouched so the next sweep retries this anime cleanly). Outer
    transaction stays alive — caller commits step2 writes alongside
    `_advance_anime_freshness` once both succeed. Surfaces a typed failure
    (not a bare None) so the dispatcher records which anime + why in
    `result_summary.probe_failures`, symmetric to step 1.

    See `_try_step1_refresh` for the savepoint + pre-capture rationale.
    """
    anime_id_for_log = anime.id
    anime_uuid_for_log = str(anime.uuid)
    anime_title_for_log = anime.title
    anime_name_eng_for_log = anime.name_eng
    anime_name_jap_for_log = anime.name_jap
    try:
        async with session.begin_nested():
            return await _probe_relations_for_anime(
                session, anime, raw_payloads, exclusions, scraper,
            )
    except Exception as exc:
        logger.exception(
            "Relations probe failed for anime %s (%s); field-diff "
            "preserved, AnimeFreshness left unchanged so next sweep retries",
            anime_id_for_log, anime_title_for_log,
        )
        return ProbeFailure(
            anime_uuid=anime_uuid_for_log,
            title=anime_title_for_log,
            name_eng=anime_name_eng_for_log,
            name_jap=anime_name_jap_for_log,
            error_category=classify_error(exc),
            error_message=(str(exc) or exc.__class__.__name__)[:500],
        )


async def _remove_hentai_anime(session: AsyncSession, anime: Anime) -> HentaiRemoval:
    """Delete a hentai anime + all its media and blacklist every media mal_id.
    Blacklist BEFORE the delete so the mal_ids land in `media_unwanted` (no FK
    to media, so it survives the cascade) and a later probe/search BFS skips
    them via the excluded-ids gate. Uses a Core `delete(Anime)` (DB-level
    ON DELETE CASCADE) rather than `session.delete(anime)`: the ORM cascade
    would lazy-load each media's `lazy="raise"` children to delete them and
    trip the guard — the same pattern `scripts/delete_anime_by_title` uses.
    Snapshots the identifiers into the marker first (the delete expires the
    ORM attrs)."""
    removal = HentaiRemoval(
        anime_uuid=str(anime.uuid),
        title=anime.title,
        name_eng=anime.name_eng,
        name_jap=anime.name_jap,
        mal_ids=[m.mal_id for m in anime.media],
    )
    await create_unwanted_media(
        session,
        {(m.mal_id, m.title, "Hentai") for m in anime.media},
    )
    await session.execute(delete(Anime).where(Anime.id == anime.id))
    return removal


async def _refresh_one_anime(
    session: AsyncSession,
    anime: Anime,
    media_to_refresh: list[Media],
    scraper: MalScraper,
) -> RefreshResult | HentaiRemoval:
    """Refresh only the individually-due media (`media_to_refresh`), not
    the whole umbrella — the v0.14.8 media-level conversion. Stable
    siblings keep their MediaFreshness untouched and pay no MAL call.

    AnimeFreshness is intentionally NOT touched here — the dispatcher
    advances it after a successful probe so a failed probe can leave
    last_checked_at unchanged and force re-selection next sweep.

    Two diff buckets:
    - volatile (score/scored_by/episodes/airing_status/aired_to) gates the
      per-media stability counter (advanced here) and the per-anime one
      (`volatile_changed`, OR'd across the refreshed media)
    - metadata (description/title/name_*/cover_image/age_rating/...) does
      NOT reset stability — a late-arriving English title shouldn't kick
      a settled tier-4 media back to weekly polling — but does fire
      embedding regen + umbrella reclassification so search stays current.
    """
    now = datetime.now(UTC)
    volatile_changed = False
    raw_payloads: dict[int, dict] = {}
    media_changes: list[dict] = []
    gone_upstream: list[dict] = []

    for media in media_to_refresh:
        try:
            raw = await scraper.refresh_anime(media.mal_id)
        except httpx.HTTPStatusError as exc:
            # 404 is the one refresh failure that is about this row rather than
            # about MAL: the entry was deleted upstream and will never come back
            # on its own. So it is handled here and the loop carries on — a dead
            # entry in a franchise with dozens of media must not cost its
            # siblings their refresh. Everything else propagates and stays an
            # ordinary retryable failure that rolls this anime's savepoint back.
            if exc.response.status_code != 404:
                raise
            # Both writes land inside the savepoint that already owns this row,
            # so they are atomic with each other. Splitting them would allow a
            # stamped clock with nothing in the queue — the media would then go
            # quiet for the whole long-tail window with no record for the admin.
            raised = await delete_candidate_service.raise_sweep_404_candidate(
                session, media,
            )
            # reset=False advances the stability counter as well as the
            # timestamp, and that half is load-bearing: the stabilizing tier is
            # a bare `stable_check_count < 3` with no staleness term, so a media
            # still inside it is due every night no matter how recently it was
            # checked. Stamping the clock alone would not stop the nightly retry
            # for a media that 404s soon after it was first scraped.
            _advance_media_freshness(
                media, media_changed=False, is_media_airing=False, now=now,
            )
            logger.info(
                "MAL 404 on media mal_id=%s — %s and backed its refresh off to "
                "the long-tail window",
                media.mal_id,
                "raised a delete candidate" if raised
                else "left the existing curation decision alone",
            )
            gone_upstream.append({
                "anime_uuid": str(anime.uuid),
                "anime_title": anime.title,
                "anime_name_eng": anime.name_eng,
                "anime_name_jap": anime.name_jap,
                "media_uuid": str(media.uuid),
                "media_title": media.title,
                "media_name_eng": media.name_eng,
                "media_name_jap": media.name_jap,
                "media_mal_id": media.mal_id,
                # False when a dismissal already exists for this mal_id.
                "candidate_raised": raised,
            })
            continue
        raw_payloads[media.mal_id] = raw
        payload = scraper.extract_information(raw)

        # Hentai self-defense (v0.14.14): MAL reclassified this media as
        # Hentai (genre or Rx rating) since it was scraped. The fresh-scrape
        # BFS blacklists hentai on the way in; the sweep must do the same or a
        # flipped title lingers in the catalog. Remove the WHOLE anime + its
        # media from the catalog and blacklist every member so it can't be
        # re-added, then bail — no point diffing/reclassifying a row we delete.
        if is_hentai(payload):
            return await _remove_hentai_anime(session, anime)

        dynamic: list[dict] = []
        static: list[dict] = []
        media_volatile_changed = _apply_media_diff(media, payload, diff_sink=dynamic)
        if media_volatile_changed:
            volatile_changed = True

        await _apply_metadata_diff(
            session, media, payload, diff_sink=static,
        )

        genre_drift = await _apply_genre_diff(session, media, payload)
        studio_drift = await _apply_studio_diff(session, media, payload)
        # Unmapped MAL codes: docs/features/jobs.md, "Unmapped MAL codes".
        unknown_mal_values = [
            {"field": column, "old": _jsonable(getattr(media, column)), "new": code}
            for column, code in unknown_mal_codes(raw).items()
        ]

        if dynamic or static or genre_drift or studio_drift or unknown_mal_values:
            # Carry name_eng / name_jap alongside the romaji title so the
            # admin detail page can respect the viewer's name_language
            # setting (same convention as the rest of the UI) without a
            # round-trip back to /anime or /media.
            media_changes.append({
                "anime_id": anime.id,
                "anime_uuid": str(anime.uuid),
                "anime_title": anime.title,
                "anime_name_eng": anime.name_eng,
                "anime_name_jap": anime.name_jap,
                "media_id": media.id,
                "media_uuid": str(media.uuid),
                "media_mal_id": media.mal_id,
                "media_title": media.title,
                "media_name_eng": media.name_eng,
                "media_name_jap": media.name_jap,
                "media_relation_type": media.relation_type.value,
                "dynamic": dynamic,
                "static": static,
                "genre_drift": genre_drift,
                "studio_drift": studio_drift,
                "unknown_mal_values": unknown_mal_values,
            })

        _advance_media_freshness(
            media,
            media_changed=media_volatile_changed,
            is_media_airing=(
                media.airing_status == AIRING_STATUS_CURRENTLY_AIRING
            ),
            now=now,
        )

        # The MAL v2 detail response bundles `related_anime`; refresh the
        # sidecar so bridge edges land for pre-v0.14.1 rows scraped
        # under the dangling-edge filter, and so MAL adding a new
        # sequel/alt-version flows into the catalog over the nightly
        # sweep instead of needing a manual re-scrape. Not counted as
        # volatile_changed — edge churn is structural metadata, not the
        # volatile canonical fields the stable counter tracks.
        fresh_edges: list[list[int | str]] = [
            [t, r] for t, r in parse_relation_edges(raw.get("related_anime") or [])
        ]
        if media.relation_edges is None:
            media.relation_edges = MediaRelationEdges(
                edges=fresh_edges, last_fetched_at=now,
            )
        elif (
            media.relation_edges.edges != fresh_edges
            or media.relation_edges.last_fetched_at is None
        ):
            # Stamp + write only when something actually changed, or
            # when the timestamp is missing (defensive — backfiller +
            # migration should have stamped everything, but a sidecar
            # created without the stamp shouldn't keep escaping the
            # gate). Steady-state empty-relations rows whose edges
            # echo back unchanged skip the UPDATE entirely.
            media.relation_edges.edges = fresh_edges
            media.relation_edges.last_fetched_at = now

    # Umbrella reclassification after per-media diffs: if any anchor-
    # touching field shifted, rewrites the 7 umbrella fields + regenerates
    # AnimeSearch on its own. Cheap when nothing drifted — drift detection
    # is a few in-memory comparisons. Called inside step 1's savepoint so
    # an embedding-regen crash rolls back the per-media writes too.
    umbrella_diff = await reclassify_anime(session, anime)

    is_currently_airing = any(
        m.airing_status == AIRING_STATUS_CURRENTLY_AIRING for m in anime.media
    )
    return RefreshResult(
        volatile_changed=volatile_changed,
        raw_payloads=raw_payloads,
        is_currently_airing=is_currently_airing,
        umbrella_diff=umbrella_diff,
        media_changes=media_changes,
        gone_upstream=gone_upstream,
    )


def _bump_stability(freshness, *, reset: bool, now: datetime) -> None:
    """Advance an existing freshness sidecar (anime or media — both carry
    `last_checked_at` + `stable_check_count`): stamp the check time and
    either reset the stability counter to 0 or climb it toward the cap.
    The None-creation case stays at each caller since the row type differs."""
    freshness.last_checked_at = now
    if reset:
        freshness.stable_check_count = 0
    else:
        freshness.stable_check_count = min(
            (freshness.stable_check_count or 0) + 1, _STABLE_COUNT_CAP,
        )


def _advance_anime_freshness(
    anime: Anime, anime_changed: bool, is_currently_airing: bool,
) -> None:
    """Per-anime probe clock. Skipping this call after a probe failure keeps
    the anime in tier 3/4 for the next sweep — the tier query reads
    last_checked_at."""
    now = datetime.now(UTC)
    if anime.freshness is None:
        anime.freshness = AnimeFreshness(last_checked_at=now, stable_check_count=0)
        return
    _bump_stability(
        anime.freshness, reset=is_currently_airing or anime_changed, now=now,
    )


def _advance_media_freshness(
    media: Media, media_changed: bool, is_media_airing: bool, now: datetime,
) -> None:
    """Per-media refresh clock (v0.14.8). `MediaFreshness.last_checked_at` +
    `stable_check_count` drive `select_due_media_for_sweep`: the counter
    resets when this media is airing or its volatile fields changed,
    otherwise climbs. Called for every refreshed media; stable siblings that
    weren't refreshed keep their existing freshness untouched."""
    if media.freshness is None:
        # Defensive: save_service creates the sidecar on insert and the
        # migration backfilled existing rows, but a legacy/test row could
        # still be missing one.
        media.freshness = MediaFreshness(last_checked_at=now, stable_check_count=0)
        return
    _bump_stability(media.freshness, reset=is_media_airing or media_changed, now=now)


def _qualifies_for_relations_probe(anime: Anime, is_currently_airing: bool) -> bool:
    """Probe relations only on tier 3 + tier 4 anime. Tier 1 (currently
    airing) is re-checked daily so a sequel surfaces within a day
    anyway; tier 2 (stable_check_count < SWEEP_STABILIZE_THRESHOLD) is the
    brand-new-anime cohort where there's no announcement to discover.

    Under media-level selection an anime is "touched" whenever any of its
    media is due, which on the weekly cycle (`_on_weekly_cycle`) is weekly. The
    7-day AnimeFreshness floor keeps the probe (the expensive /relations
    BFS) at that cadence even when an anime's media happen to drain across
    consecutive nights: probe at most once per week per anime, retrying
    failures (which leave last_checked_at stale)."""
    if is_currently_airing:
        return False
    if not anime.freshness:
        return False
    if (anime.freshness.stable_check_count or 0) < SWEEP_STABILIZE_THRESHOLD:
        return False
    last_probe = anime.freshness.last_checked_at
    if last_probe is None:
        return True
    return last_probe < datetime.now(UTC) - timedelta(days=PROBE_CADENCE_DAYS)


async def _probe_relations_for_anime(
    session: AsyncSession,
    anime: Anime,
    raw_payloads: dict[int, dict],
    exclusions: set[int],
    scraper: MalScraper,
) -> list[dict]:
    """For each Main media on the parent anime, walk its MAL relation graph
    via `MalScraper.search_title` seeded by the media's mal_id (skipping
    the title-fuzzy `q=` step that would otherwise pull in unrelated top-3
    matches). Newly-discovered media land on the existing parent anime via
    `attach_search_result_to_anime`. Disjoint sub-graphs (e.g. Vigilante
    branch off BNHA) get reached because each main media is seeded in its
    own BFS pass with fresh `visited_ids` — `is_main_story=False` nodes
    that wouldn't expand under the BNHA seed get to lead their own walk.

    Returns the list of attached media as
    `{"media_uuid", "title", "name_eng", "name_jap"}` dicts
    (empty when nothing was attached — stays falsy for the caller's
    `if probe_added:` check), so the sweep can report which media the probe
    pulled in. `exclusions` is mutated in place: every newly-saved mal_id is
    added so later seeds in the same sweep skip re-saving it."""
    main_mal_ids = [m.mal_id for m in anime.media if m.relation_type == RelationType.Main]
    attached: list[dict] = []
    for seed_mal_id in main_mal_ids:
        try:
            relations_list, all_info, unwanted_media = await scraper.search_title(
                title=None,
                excluded_mal_ids=exclusions,
                seed_mal_id=seed_mal_id,
                seed_payload=raw_payloads.get(seed_mal_id),
            )
        except (AnimeNotFoundError, MalIdNotFoundError):
            # Both mean the seed is gone, and the probe path raises the second:
            # it passes `seed_mal_id`, so MAL's 404 comes back from the exact-id
            # fetch. They are siblings under PermanentPhsarError, not parent and
            # child, so catching one does not catch the other. A seed stays in
            # `anime.media` until an admin acts on its delete candidate, so
            # missing this re-fails the probe on every sweep that touches the
            # anime — and a failed probe leaves AnimeFreshness unstamped, so the
            # franchise stops discovering new sequels entirely.
            logger.warning(
                "Probe seed mal_id=%d for anime %s disappeared from MAL; skipping seed",
                seed_mal_id, anime.title,
            )
            continue

        if unwanted_media:
            # No inner try/except: a flush() failure here (IntegrityError,
            # connection drop) leaves the session in PendingRollbackError
            # state, and swallowing it would surface as a confusing
            # cascade in the next attach_search_result_to_anime call.
            # Let it propagate to the outer probe handler, which rolls
            # back step 2 only and leaves AnimeFreshness untouched so
            # the next sweep retries this anime cleanly.
            await create_unwanted_media(session, unwanted_media)
            # Mark unwanted mal_ids as excluded so the next main's BFS
            # skips them instead of re-fetching only to re-discard.
            for mal_id, _title, _reason in unwanted_media:
                exclusions.add(mal_id)

        for graph, edges, _cross_links in relations_list:
            # Probe path doesn't pass through search_mal_api, so stamp
            # relation_type here before attach reads it.
            classify_and_stamp(graph, edges, all_info)
            await attach_search_result_to_anime(
                session, anime, graph, all_info, edges=edges, saved_sink=attached,
            )
            for mal_id in graph:
                exclusions.add(mal_id)

    return attached


def _weighted_score(score: float | None, scored_by: int | None) -> float | None:
    """`score * log10(scored_by + 1)` — same formula used by the search
    ranking helpers (anime_dao / media_dao). Returns None when either
    side is missing so the caller can treat absent-vs-present as a
    structural change instead of comparing 0 to None."""
    if score is None or not scored_by:
        return None
    return score * math.log10(scored_by + 1)


# Fields whose change regenerates the MediaSearch embedding.
# `encode_description` encodes the titles with the description, so a
# title-side change invalidates it too — same reason the anime-side
# reclassifier collapses these into a single regen trigger.
_EMBEDDING_TEXT_FIELDS = ("title", "name_eng", "name_jap", "other_names", "description")

# Fields refreshed but not part of any embedding — pure DB updates.
# Includes the v0.14.14 self-heal set: static columns set once at creation that
# a sweep should be able to correct — an exact runtime (duration_seconds), a
# season fix (from MAL), or `mal_url` (locally derived from mal_id, so this only
# ever normalizes a Jikan-era slug URL `/anime/{id}/{slug}` to the canonical
# `/anime/{id}` form — a no-op for MAL-era rows, never a MAL "correction").
# Handled in the metadata bucket (NOT the volatile one) so a late correction
# lands WITHOUT resetting the stability counter — a settled anime shouldn't drop
# back to weekly polling over a duration typo. All None-guarded in the loop below
# so a MAL omission never nulls a populated value, save a season MAL withdrew
# (`_withdrawn_on_mal`), cleared after the loop. media_type, anime_season_name
# and aired_from are self-healed too but need special handling (enum coercion /
# date parse) so they live outside this tuple. The translated enum columns need
# none — extract_information already emits members — so they join it as listed.
_METADATA_NONTEXT_FIELDS = (
    "cover_image", *_TRANSLATED_COLUMNS,
    "duration_seconds", "anime_season_year", "mal_url",
)

# Valid enum values — the guards for the media_type / anime_season_name
# self-heals so a freak music/cm/pv (which extract_information passes through
# un-translated for the scrape-time skip rule) or a stray season string can't
# crash the savepoint on an existing row.
_VALID_MEDIA_TYPES = frozenset(mt.value for mt in MediaType)
_VALID_SEASON_NAMES = frozenset(s.value for s in SeasonType)


def _withdrawn_on_mal(payload: dict) -> bool:
    """MAL lists the media as not yet aired with neither a premiere date nor a season; while it
    does, both clear ours past the None-guards (docs/features/jobs.md, "A date MAL withdraws
    clears ours")."""
    return (
        payload.get("airing_status") == AIRING_STATUS_NOT_YET_AIRED
        and payload.get("aired_from") is None
        and payload.get("anime_season_name") is None
    )


def _jsonable(value: object) -> object:
    """Coerce values into a JSONB-safe shape for the diff sink. Date-valued
    captures are the only ones Python's default json encoder rejects (the JSONB
    column's serializer goes through `json.dumps`); every other field in
    result_summary is already primitive/list/dict."""
    if isinstance(value, date):
        return value.isoformat()
    return value


async def _apply_metadata_diff(
    session: AsyncSession, media: Media, payload: dict,
    *, diff_sink: list[dict] | None = None,
) -> bool:
    """Refresh non-volatile fields (description, titles, cover, age rating,
    source) from MAL. Regenerates the media's MediaSearch embedding
    when any text-bearing field changed. Returns True when something
    landed so the dispatcher can count it.

    Stability counter is intentionally NOT touched — a late-arriving
    English title or a polished synopsis should refresh the row without
    kicking a settled anime back to weekly polling. See `_apply_media_diff`
    for the volatile bucket that *does* gate stability.

    Genre / studio drift is handled separately (next commit) so the M2M
    plumbing stays out of this simple-column path.

    `diff_sink` is the v2 result_summary capture: dispatcher passes a
    list to collect per-field {field, old, new} entries; production
    callers that don't care leave it None.
    """
    text_changed = False
    other_changed = False

    def _capture(field: str, old: object, new: object) -> None:
        if diff_sink is not None:
            diff_sink.append({"field": field, "old": _jsonable(old), "new": _jsonable(new)})

    def _heal_enum(field: str, enum_cls, valid_values: frozenset[str]) -> bool:
        """Self-heal an Enum-typed column from the MAL payload, returning True
        when a change landed. Coerce to the enum MEMBER, not the bare string:
        SQLAlchemy only coerces an Enum column at flush, so a raw-string
        assignment leaves the in-memory attribute a `str` — and
        reclassify_anime (same savepoint, before commit) reads e.g.
        `media.media_type.value`, which then blows up with "'str' object has
        no attribute 'value'". The valid-values guard does double duty: it
        rejects an untranslatable value (a freak music/cm/pv that
        extract_information passes through un-translated for the scrape-time
        skip rule) AND folds in the MAL-omitted (None) skip, so no separate
        None guard is needed."""
        new_val = payload.get(field)
        current = getattr(media, field)
        if new_val in valid_values and current != new_val:
            _capture(field, current, new_val)
            setattr(media, field, enum_cls(new_val))
            return True
        return False

    for field in _EMBEDDING_TEXT_FIELDS:
        new_val = payload.get(field)
        if field == "other_names":
            # MAL doesn't return title_synonyms in a stable order, so
            # compare as a set — without this, a pure reorder would fire
            # the ~30 ms embedding regen on noise. Storage keeps the
            # latest order only when the set actually changed.
            current = list(getattr(media, field) or [])
            new_val = list(new_val or [])
            if set(current) != set(new_val):
                _capture(field, current, new_val)
                setattr(media, field, new_val)
                text_changed = True
            continue
        # Don't clobber a populated value with None — mirrors the volatile
        # bucket's "MAL response omitted the field" guard.
        if new_val is None:
            continue
        current = getattr(media, field)
        if current != new_val:
            _capture(field, current, new_val)
            setattr(media, field, new_val)
            text_changed = True

    for field in _METADATA_NONTEXT_FIELDS:
        new_val = payload.get(field)
        if new_val is None:
            continue
        current = getattr(media, field)
        if current != new_val:
            _capture(field, current, new_val)
            setattr(media, field, new_val)
            other_changed = True

    # Enum-typed self-heals (v0.14.14): media_type (MAL reclassifies
    # TV↔ONA↔Movie) and anime_season_name. Handled here rather than in the
    # generic string loop above because Enum columns need coercion to a member
    # (see _heal_enum). Feeds the reclassify step the sweep runs after the diffs.
    other_changed |= _heal_enum("media_type", MediaType, _VALID_MEDIA_TYPES)
    other_changed |= _heal_enum("anime_season_name", SeasonType, _VALID_SEASON_NAMES)

    # The season goes with a withdrawn premiere date (`_withdrawn_on_mal`).
    if _withdrawn_on_mal(payload):
        for field in ("anime_season_name", "anime_season_year"):
            current = getattr(media, field)
            if current is not None:
                _capture(field, current, None)
                setattr(media, field, None)
                other_changed = True

    if text_changed:
        # Same DELETE-then-INSERT discipline as anime-side regen: a new
        # MediaSearch row replaces the old, encode runs before the DELETE
        # so an encode failure leaves the prior embedding intact.
        await regenerate_media_embedding(
            session,
            media.id,
            title_texts=[
                media.title,
                media.name_eng,
                media.name_jap,
                *(media.other_names or []),
            ],
            description_text=media.description or "",
        )

    return text_changed or other_changed


def _emit_drift_report(
    media: Media, field: str, kind: str, old: set[str], new: set[str],
    *, unknown_tags: list[str] | None = None,
) -> dict:
    """Build the plain-dict report the sweep stashes directly in
    `result_summary`'s JSONB. The audit log lets the admin roll back
    after the fact, so clean applied drifts don't get a per-row warning
    — only unknown genre tags do (those need seeder updates before the
    NEXT sweep can finish the job).
    """
    report = {
        "field": field,
        "media_mal_id": media.mal_id,
        "media_title": media.title,
        "kind": kind,
        "old": sorted(old),
        "new": sorted(new),
        "unknown_tags": unknown_tags or [],
    }
    if unknown_tags:
        logger.warning(
            "%s drift on media %s (mal_id=%s): known additions applied, "
            "unknown tags skipped pending seeder update: %s",
            field, media.title, media.mal_id, unknown_tags,
        )
    return report


async def _apply_genre_diff(
    session: AsyncSession, media: Media, payload: dict,
) -> dict | None:
    """Detect + apply genre drift against MAL's latest tags.

    Removals are applied (delete the MediaGenre rows). Additions of
    tags in our `genre` seed table are applied. Unknown additions are
    SKIPPED — we don't silently seed new genres because the seeder is
    the deliberate source of truth for the user-facing taxonomy. The
    report surfaces them so the admin can decide to add them to the
    seeder; the next sweep will pick them up.

    Trade-off (v0.14.5): we previously only auto-applied pure-addition
    of all-known tags, leaving removals + mixed cases as log-only. That
    surfaced the same drift on every sweep with no resolution path. The
    v2 audit log makes silent rewrites safer because rollback is now a
    matter of reading the relevant job's per-media diff.
    """
    current = {mg.genre.name for mg in media.media_genre if mg.genre is not None}
    new = set(payload.get("genres") or [])
    if current == new:
        return None

    removed = current - new
    added = new - current

    if removed:
        await session.execute(
            delete(MediaGenre)
            .where(MediaGenre.media_id == media.id)
            .where(MediaGenre.genre.has(Genre.name.in_(removed)))
        )

    unknown: list[str] = []
    if added:
        known = {
            g.name: g
            for g in await GenreDAO().get_all_by_field(session, "name", list(added))
        }
        for name in added:
            existing = known.get(name)
            if existing is None:
                unknown.append(name)
            else:
                session.add(MediaGenre(media_id=media.id, genre_id=existing.id))
        unknown.sort()

    await session.flush()
    kind = _DRIFT_APPLIED_WITH_UNKNOWNS if unknown else _DRIFT_APPLIED
    return _emit_drift_report(media, "genres", kind, current, new, unknown_tags=unknown)


async def _apply_studio_diff(
    session: AsyncSession, media: Media, payload: dict,
) -> dict | None:
    """Detect + apply studio drift. Removals delete the MediaStudio
    rows. Additions auto-CREATE a Studio row when MAL emits a name we
    haven't seen before — studios are a discovered taxonomy (co-pro
    credits, outsourced animation studios surface after airing), not a
    curated seed list like genres."""
    current = {ms.studio.name for ms in media.media_studio if ms.studio is not None}
    new = set(payload.get("studio") or [])
    if current == new:
        return None

    removed = current - new
    added = new - current

    if removed:
        await session.execute(
            delete(MediaStudio)
            .where(MediaStudio.media_id == media.id)
            .where(MediaStudio.studio.has(Studio.name.in_(removed)))
        )

    if added:
        existing = {
            s.name: s
            for s in await StudioDAO().get_all_by_field(session, "name", list(added))
        }
        for name in added:
            studio = existing.get(name)
            if studio is None:
                studio = Studio(name=name)
                session.add(studio)
                await session.flush()
            session.add(MediaStudio(media_id=media.id, studio_id=studio.id))

    await session.flush()
    return _emit_drift_report(media, "studios", _DRIFT_APPLIED, current, new)


def _apply_media_diff(
    media: Media, payload: dict, *, diff_sink: list[dict] | None = None,
) -> bool:
    """Compare payload against media for the volatile fields and mutate
    in place. Returns True if anything *meaningfully* changed (i.e.
    enough that the per-anime stability counter should reset).

    `diff_sink` is the v2 result_summary capture: dispatcher passes a
    list to collect {field, old, new} entries for every WRITE (not just
    stability-resetting ones — admins inspecting the detail page want
    to see microscopic score deltas too). The bool return still gates
    the stability counter.
    """
    changed = False

    def _capture(field: str, old: object, new: object) -> None:
        if diff_sink is not None:
            diff_sink.append({"field": field, "old": _jsonable(old), "new": _jsonable(new)})

    # +1 vote on a 5M-vote anime is meaningless drift — use the weighted
    # formula and only reset stability when the delta crosses
    # _SCORE_STABILITY_THRESHOLD. Skip the write entirely if scored_by is
    # falsy: extract_information coerces MAL's None to 0 for the not-null
    # insert column, so a 0 here means the refresh response omitted the
    # field, and overwriting a populated count would be silent data loss.
    new_score = payload.get("score")
    new_scored_by = payload.get("scored_by")
    if new_scored_by:
        old_score = media.score
        old_scored_by = media.scored_by
        old_weighted = _weighted_score(old_score, old_scored_by)
        new_weighted = _weighted_score(new_score, new_scored_by)
        if old_score != new_score:
            _capture("score", old_score, new_score)
        if old_scored_by != new_scored_by:
            _capture("scored_by", old_scored_by, new_scored_by)
        media.score = new_score
        media.scored_by = new_scored_by
        if (old_weighted is None) != (new_weighted is None):
            # First votes coming in (score=None → 8.0, or scored_by 0 → N) is
            # a structural transition, not noise.
            changed = True
        elif (
            old_weighted is not None
            and new_weighted is not None
            and abs(new_weighted - old_weighted) >= _SCORE_STABILITY_THRESHOLD
        ):
            changed = True

    new_episodes = payload.get("episodes")
    # Skip when MAL omitted the field on a populated row — mirrors the
    # scored_by guard above. extract_information returns None when the
    # /full response leaves episodes off (observed transient behavior);
    # writing that back would silently null a populated count and reset
    # stability. Allow None → value (the reveal direction) and
    # value → value (legitimate updates).
    if new_episodes is not None and media.episodes != new_episodes:
        if media.episodes is None:
            # We don't auto-bump ratings.episodes_watched: a user with
            # the show on their watchlist may have only watched part.
            # Surface in logs so an admin can investigate scope of the
            # backfill manually.
            logger.info(
                "Episode count revealed for media %s ('%s'): %d",
                media.id, media.title, new_episodes,
            )
        _capture("episodes", media.episodes, new_episodes)
        media.episodes = new_episodes
        changed = True

    new_airing_status = payload.get("airing_status")
    # airing_status is NOT NULL — refuse to clobber with a missing value.
    if new_airing_status is not None and media.airing_status != new_airing_status:
        _capture("airing_status", media.airing_status, new_airing_status)
        media.airing_status = new_airing_status
        changed = True

    # None-guarded like every sibling volatile field: a transient MAL
    # response that omits end_date on a finished media must not null a
    # populated aired_to (and reset its stability counter).
    new_aired_to = parse_mal_date(payload.get("aired_to"))
    if new_aired_to is not None and media.aired_to != new_aired_to:
        _capture("aired_to", media.aired_to, new_aired_to)
        media.aired_to = new_aired_to
        changed = True

    # aired_from self-heal (v0.14.14): the volatile bucket already refreshes
    # aired_to; aired_from was asymmetric and never corrected. Write it too —
    # but do NOT flip `changed`: a premiere-date correction is a rare
    # structural fix, not the volatile churn the stability counter tracks.
    # None-guarded so a MAL omission never nulls a populated premiere date,
    # except a date MAL withdrew from a media still unaired (`_withdrawn_on_mal`).
    new_aired_from = parse_mal_date(payload.get("aired_from"))
    if (new_aired_from is not None or _withdrawn_on_mal(payload)) and media.aired_from != new_aired_from:
        _capture("aired_from", media.aired_from, new_aired_from)
        media.aired_from = new_aired_from

    return changed
