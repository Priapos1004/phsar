from datetime import date, datetime
from enum import Enum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.models.users import RoleType
from app.schemas.common_schema import ConfirmText


class PendingReclassification(BaseModel):
    """One media row whose relation_type would change if the admin
    proceeds with the merge. Surfaced under each pending candidate so
    the admin sees the consequence of the merge — substance-gate
    demotions, alternative-version labels, anchor flips reflected as
    main → side_story — before clicking the button."""
    media_uuid: str
    title: str
    # eng/jap so the admin card can render the media title in the admin's
    # name-language setting (via the frontend's resolveTitle), matching the
    # anime-level summary + the job-detail media cards.
    name_eng: str | None = None
    name_jap: str | None = None
    old_relation_type: str
    new_relation_type: str


class MergeCandidateAnimeSummary(BaseModel):
    """Side-by-side card payload for the admin UI: just enough to compare
    two anime at a glance without round-tripping back to /anime?uuid=.
    `earliest_aired_from` (a `Media.premiere_day`, so not shown) and `rating_count`
    drive the recommended-keep ordering: which side is surfaced as A."""
    uuid: str
    title: str
    name_eng: str | None = None
    name_jap: str | None = None
    media_count: int
    studios: list[str]
    earliest_year: int | None = None
    earliest_aired_from: date | None = None
    rating_count: int = 0


class FinishedAnimeItem(BaseModel):
    """A story-complete anime for the admin Completion tab. Carries the cover
    image so the admin can recognize the title at a glance, plus the audit trail
    (who marked it + when) like the registration-token list."""
    uuid: str
    title: str
    name_eng: str | None = None
    name_jap: str | None = None
    cover_image: str | None = None
    marked_by_username: str | None = None
    marked_at: datetime


class FollowingSplitMember(BaseModel):
    """One media the split would move out, and the side of the pair it is on now."""
    media_uuid: str
    title: str
    name_eng: str | None = None
    name_jap: str | None = None
    anime_uuid: str


class FollowingSplit(BaseModel):
    """The split candidate a merge would raise: one cluster per new anime, as the
    split queue would list it."""
    clusters: list[list[FollowingSplitMember]]
    # The sides whose keeping raises it.
    raised_if_kept: list[str]


class MergeCandidateListItem(BaseModel):
    uuid: str
    similarity_score: float
    detected_by: str
    created_at: datetime
    # Set only in the dismissed-decisions list (when the candidate was
    # dismissed); None for pending rows. Lets the admin sort/recognise past
    # decisions without a separate DTO.
    dismissed_at: datetime | None = None
    anime_a: MergeCandidateAnimeSummary
    anime_b: MergeCandidateAnimeSummary
    pending_reclassifications: list[PendingReclassification] = Field(default_factory=list)
    # None where the merged anime holds no separate series, and in the dismissed list.
    following_split: FollowingSplit | None = None


class MergeRequest(BaseModel):
    """Optional body for POST /admin/merge-candidates/merge. When
    `keep_uuid` matches the candidate's anime_b, the merge swaps direction
    so the admin's preferred side is the survivor."""
    keep_uuid: UUID | None = None


class MergeResult(BaseModel):
    """Returned after a successful merge so the frontend can navigate to
    the surviving anime detail page."""
    surviving_anime_uuid: str


class MergeBackfillResult(BaseModel):
    """Returned by the manual re-detect trigger. `inserted` is the number
    of new pending pairs created by this run; the backfiller is idempotent
    so repeated clicks return 0 once everything is flagged."""
    inserted: int


class SplitClusterMember(BaseModel):
    """One media row inside a proposed split cluster. The admin sees a
    list of these per cluster to verify which media will land in the
    new anime row after split execution."""
    media_uuid: str
    mal_id: int
    title: str
    # eng/jap so the cluster-member titles render in the admin's name-language
    # setting (frontend resolveTitle), like the anime-level summary.
    name_eng: str | None = None
    name_jap: str | None = None
    media_type: str
    relation_type: str


class SplitClusterPreview(BaseModel):
    """A single disjoint substance-passing chain detected under the
    source anime. After split execution, one new Anime row gets created
    per cluster, anchored at `suggested_anchor_mal_id`. `bridge_edges`
    surfaces the MAL relations that absorbed this cluster so admin sees
    WHY it was bundled (e.g., a single `spin-off` edge to the parent's
    main, or no edge at all for orphans via dropped/dangling relations).
    """
    suggested_anchor_mal_id: int
    members: list[SplitClusterMember]
    substance_member_mal_ids: list[int]
    bridge_edges: list[tuple[int, int, str]] = Field(default_factory=list)


class SplitCandidateListItem(BaseModel):
    """One row in the admin Split Candidates queue. Mirrors
    MergeCandidateListItem's shape but holds N clusters instead of an
    A/B pair — the splitter is single-source-multi-target."""
    uuid: str
    detected_by: str
    created_at: datetime
    # Set only in the dismissed-decisions list; None for pending rows.
    dismissed_at: datetime | None = None
    source_anime: MergeCandidateAnimeSummary
    clusters: list[SplitClusterPreview]


class DeleteCandidateListItem(BaseModel):
    """One row in the admin Delete Candidates queue.

    Unlike its merge/split siblings this describes a MEDIA, not an anime, and
    every field is a snapshot the backend computed — the card renders the
    verdict and must not re-derive it.

    `anime_title` / `anime_media_count` are the franchise context, and
    `rating_count` / `watchlist_count` the user-data pre-flight. What each is for:
    `docs/features/curation.md`.
    """
    uuid: str
    detected_by: str
    created_at: datetime
    # Set only in the dismissed-decisions list; None for pending rows.
    dismissed_at: datetime | None = None
    # Identity snapshot. Survives the deletion this row records, so a resolved
    # row still renders after its media is gone.
    mal_id: int
    title: str
    name_eng: str | None = None
    name_jap: str | None = None
    # Null once the media has been deleted (ON DELETE SET NULL), which is also
    # what tells the card there is nothing left to link to.
    media_uuid: str | None = None
    anime_title: str | None = None
    anime_media_count: int = 0
    # Why it was flagged. Both are null on a `sweep_404` row — the media is
    # gone upstream, so its last-known vote count says nothing useful.
    scored_by: int | None = None
    media_type: str | None = None
    rating_count: int = 0
    watchlist_count: int = 0


class DeleteCandidateRemoveRequest(BaseModel):
    """Body for applying a delete candidate. `confirm` must equal the caller's
    username — this destroys catalogue rows and cascades to any ratings,
    watchlist entries and watch history hanging off them.

    `blacklist` records the mal_id in `media_unwanted` so no later sweep, probe
    or scrape re-adds it. Defaults false — see `docs/features/curation.md` for
    why that asymmetry is deliberate.
    """
    confirm: ConfirmText
    blacklist: bool = False


class DeleteBackfillResult(BaseModel):
    """Returned by the manual re-detect trigger for DeleteCandidates.
    `inserted` counts newly-raised rows; idempotent on no-change reruns."""
    inserted: int


class SplitResult(BaseModel):
    """Returned after a successful split. `surviving_anime_uuid` is the
    source anime (its media set is smaller now). `new_anime_uuids` are
    the rows created from the orphan clusters — one per cluster."""
    surviving_anime_uuid: str
    new_anime_uuids: list[str]


class SplitBackfillResult(BaseModel):
    """Returned by the manual re-detect trigger for SplitCandidates.
    `inserted` counts new or updated rows; idempotent on no-change reruns."""
    inserted: int


class ScheduledSweepResponse(BaseModel):
    """Returned by a single-job `schedule-*` endpoint so the cron can confirm
    the job is queued. For a sweep, `scheduled_at` is the timestamp
    /maintenance/status reports."""
    job_uuid: UUID
    scheduled_at: datetime


class JobEnqueuedResponse(BaseModel):
    """Lightweight 202 payload returned when an endpoint enqueues a job
    instead of doing the work synchronously. The bell + the relevant card
    pick the new row up via /jobs/mine (manual) or the dump list refresh
    (cron); `job_uuid` lets the caller track the queued row until then."""
    job_uuid: UUID


class NightlyScheduleResponse(BaseModel):
    """Returned by POST /admin/jobs/schedule-nightly: what it enqueued, and when
    (docs/features/jobs.md, "Scheduling"). A uuid is null on a night its job doesn't
    run, so a caller can tell "didn't run today" from "failed to enqueue"."""
    backup_uuid: UUID
    update_sweep_uuid: UUID
    seasonal_sweep_uuid: UUID | None = None
    upcoming_sweep_uuid: UUID | None = None
    galaxy_rebuild_uuid: UUID | None = None
    recommender_refresh_uuid: UUID | None = None
    scheduled_at: datetime


class CatalogStats(BaseModel):
    anime_count: int
    media_count: int
    anime_added_7d: int
    media_added_7d: int


class JobKindStats(BaseModel):
    """Per-kind breakdown of recently-created jobs. `failed` counts both
    retryable and permanent failures; `retryable_failed` is a subset
    showing how many of those `failed` rows could still recover (so admin
    can spot user_scrape jobs stuck on transient MAL outages vs.
    permanently-dead deterministic failures).

    `window_days` is how far back this kind's counts reach, sized per kind
    by `JOB_HEALTH_WINDOW_DAYS` in `admin_stats_service`.

    The `user_scrape` row counts user-initiated submissions only; the
    seasonal-sweep children that share kind=user_scrape but have
    requested_by_user_id=NULL are excluded so their failure rate
    (Music/PV/etc. filtering) doesn't dilute the user-facing signal."""
    kind: str
    window_days: int
    succeeded: int
    failed: int
    retryable_failed: int


class JobsStats(BaseModel):
    by_kind: list[JobKindStats]


class ActivityStats(BaseModel):
    """User activity counters over the last 7 days. `active_users` is
    distinct users with at least one rating change, scrape submission, OR
    watchlist add/edit in the window — system jobs (requested_by_user_id
    IS NULL) excluded. `watchlist_modifications` counts entries added or
    updated (modified_at) in the window."""
    active_users: int
    new_ratings: int
    scrapes_submitted: int
    watchlist_modifications: int


class SweepTierBreakdown(BaseModel):
    """Mutually-exclusive cycle-MEMBERSHIP bucket counts in priority
    cascade (an airing anime that is also stabilizing counts under
    `airing_now`, not `stabilizing`). Membership, not due-ness — counts
    reflect where each anime sits in the cycle and stay stable across
    sweeps. `weekly_cycle` = on the weekly cadence (`anime_dao._on_weekly_cycle`);
    `archival_cycle` =
    premiered over SWEEP_ARCHIVAL_AGE_YEARS ago, on the 180-day net;
    `long_cycle` = the rest, on the 90-day net. Sum equals total anime
    count, so the card can render each bucket as a share of the catalog.

    `stabilizing_by_check` breaks the `stabilizing` total down by
    `stable_check_count` (keys 0..SWEEP_STABILIZE_THRESHOLD-1, zero-filled)
    so the card can show the stabilization pipeline. Media grain: the
    media's own count; anime grain: the anime's least-settled member (MIN
    across its media). Sum of the breakdown equals `stabilizing`."""
    airing_now: int
    stabilizing: int
    stabilizing_by_check: dict[int, int]
    weekly_cycle: int
    long_cycle: int
    archival_cycle: int


class WatchlistStats(BaseModel):
    """All-users watchlist aggregates for the Overview tab. Aggregate only — no
    per-user breakdown (same privacy posture as the rest of the tab). The two
    averages use different denominators on purpose: `avg_entries_per_user` is over
    `users_with_entries` (people who actually use the watchlist — "per active
    watchlist user"), while `avg_custom_lists_per_user` is over the whole eligible
    user base (non-restricted users) so it reads as list ADOPTION — how many custom
    lists the average user has, counting the ones who made none. Both are 0 when the
    denominator is 0. `total_custom_lists` excludes the immutable default list."""
    total_entries: int
    total_anime: int
    users_with_entries: int
    avg_entries_per_user: float
    total_custom_lists: int
    avg_custom_lists_per_user: float


class DriftStat(BaseModel):
    median: float
    worst: float  # the most for a count, the lowest for the overlap


class DriftGroup(BaseModel):
    users: int
    turnover: DriftStat | None  # None for a group without users
    verdict_changes: DriftStat | None
    rbo: DriftStat | None


class RecommenderDrift(BaseModel):
    unknown: int
    quiet: DriftGroup
    active: DriftGroup


class OwnRatios(BaseModel):
    min: float
    max: float


class PriorCheck(BaseModel):
    prior: float | None  # None for a class no user had evidence in
    pooled: float | None
    own: OwnRatios | None
    users: int  # counted by `recommender_audit._check`: `pooled` and `own` are over them


class PriorClass(PriorCheck):
    factor: str
    label: str
    written: list[float]  # `recommender_audit._written`


class RecommenderPriors(BaseModel):
    classes: list[PriorClass]
    binge: PriorCheck


class RecommenderWatchThrough(BaseModel):
    users: int
    picks: int
    offered: int
    positions: dict[str, int]
    families: dict[str, int]


class RecommenderNight(BaseModel):
    job_uuid: UUID
    finished_at: datetime
    drift: RecommenderDrift


class RecommenderLatest(BaseModel):
    """The trend's last refresh."""

    watch_through: RecommenderWatchThrough
    priors: RecommenderPriors


class RecommenderOverview(BaseModel):
    """The recommender card, from the nightly refresh's audit (docs/features/recommender.md,
    "The audit"): the last audited refreshes' drift, oldest first, and the last one's watch-through and
    priors check."""
    trend: list[RecommenderNight]
    latest: RecommenderLatest | None


class AdminOverviewStats(BaseModel):
    catalog: CatalogStats
    # Unsuffixed because job health windows each kind separately — the window
    # is per row. `activity_7d` beside it really is one 7-day window.
    jobs: JobsStats
    activity_7d: ActivityStats
    watchlist: WatchlistStats
    # `sweep_tiers` is the anime-membership breakdown (every anime's cycle
    # position); `media_sweep_tiers` is the same cascade at media grain
    # (v0.14.8 — refresh selection is now media-level). The Overview card
    # toggles between them. Both reuse the SweepTierBreakdown shape.
    sweep_tiers: SweepTierBreakdown
    media_sweep_tiers: SweepTierBreakdown
    # The sweep's settled nightly load (`_media_per_night`) and its cap.
    sweep_media_per_night: int
    sweep_max_per_run: int
    recommender: RecommenderOverview


class CurationPendingCounts(BaseModel):
    """Lightweight payload for the admin bell's pinned reminder. The bell
    polls this on every tick (alongside /jobs/mine), so the endpoint
    intentionally returns just the counts — no candidate detail."""
    merge: int
    split: int
    delete: int


class ExpiryPreset(int, Enum):
    """Allowed token expiry durations in days."""
    one_day = 1
    one_week = 7
    one_month = 30


class RegistrationTokenCreateRequest(BaseModel):
    role: RoleType
    expires_in_days: ExpiryPreset = ExpiryPreset.one_week

    @field_validator("role")
    @classmethod
    def restrict_role(cls, v: RoleType) -> RoleType:
        if v == RoleType.Admin:
            raise ValueError("Cannot create registration tokens with admin role.")
        return v


class RegistrationTokenListItem(BaseModel):
    uuid: str
    token: str
    role: RoleType
    status: Literal["active", "used", "expired"]
    created_by: str
    created_at: datetime
    expires_on: datetime
    used_by: str | None = None
    used_at: datetime | None = None
