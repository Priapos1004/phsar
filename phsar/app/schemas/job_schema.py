from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.models.job import JobKind, JobStatus
from app.schemas.common_schema import DbInt, DbText


class ScrapeJobRequest(BaseModel):
    """The query is forwarded to MAL search; the dispatcher saves every
    matching anime + its connected media. Connected matches dedupe naturally
    via the BFS visited set, so no client-side disambiguation is needed.

    min_length=4 because shorter queries are ambiguous on MAL (e.g. "fma" hits
    Fullmetal Alchemist + dozens of unrelated entries) and waste a job slot. It is
    checked after stripping, so padding can't sneak a short query past it.

    `mal_id` is opt-in: when set, the BFS skips the fuzzy q= lookup and
    seeds directly from the given mal_id. The seasonal sweep uses this
    so children don't pull unrelated top-3 matches into the catalog;
    user-facing callers can still submit `{query}` only. A bare 5–6 digit
    `query` is also treated as a direct mal_id — see `_MAL_ID_QUERY` in
    `services/job_submission_service.py`.
    """
    query: Annotated[DbText, StringConstraints(strip_whitespace=True, min_length=4, max_length=200)]
    mal_id: DbInt | None = Field(default=None, ge=1)


class JobResponse(BaseModel):
    """Frontend-facing view of a Job row. Excludes columns the bell doesn't
    need (modified_at, requested_by relationship).

    `version` is the per-kind schema version of `result_summary`; the
    frontend switches on `(kind, version)` to pick a parser. See
    `app/core/job_versions.py` for the registry.

    Well-known result_summary keys (set by JobWorker / dispatchers; not all
    are present on every row):
    - "retryable": bool — set on failed rows. False when the failure is a
      PermanentPhsarError or a missing-dispatcher config error; the bell
      hides its retry button when False.
    - "anime_count" / "media_count": int — set by user_scrape on success.
    """
    model_config = ConfigDict(from_attributes=True)

    uuid: UUID
    kind: JobKind
    version: int
    status: JobStatus
    payload: dict[str, Any]
    stage: str | None
    items_total: int | None
    items_done: int
    result_summary: dict[str, Any] | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class AdminJobResponse(JobResponse):
    """Admin-only Jobs Log view. Adds the requested_by username so the
    admin can attribute user-submitted scrapes without joining client-side
    against /users. Stays as a subclass (not a flag on JobResponse) so
    /jobs/mine — owner-scoped, never needs the lookup — can't leak
    usernames by accident.

    `parent_job_uuid` exposes the seasonal_sweep parent (or null) so the
    Jobs Log can collapse the flock of system user_scrape children under
    their sweep row."""
    requested_by_username: str | None
    parent_job_uuid: UUID | None


class AdminJobsPage(BaseModel):
    """Paginated response for GET /admin/jobs. `total` reflects the full
    filter result; `items` is the current page.

    Each item's `result_summary` is **projected**: the keys only the job
    detail page renders are stripped, because they dominate an update_sweep
    row and this endpoint is polled. A list row therefore carries the
    counters and nothing built per-media — fetch `GET /admin/jobs/detail`
    for the whole summary. `LIST_OMITTED_SUMMARY_KEYS` in
    `core/job_versions.py` is the list."""
    items: list[AdminJobResponse]
    total: int
    limit: int
    offset: int
