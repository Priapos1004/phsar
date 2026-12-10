import enum
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    desc,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel

if TYPE_CHECKING:
    from app.models.users import Users


class JobKind(str, enum.Enum):
    user_scrape = "user_scrape"
    update_sweep = "update_sweep"
    seasonal_sweep = "seasonal_sweep"
    # Same discovery machinery as seasonal_sweep, but targets the NEXT season
    # so users can pre-add next-quarter shows to their watchlists. Scheduled on
    # Wednesdays in the last month of the quarter (see schedule-nightly).
    upcoming_sweep = "upcoming_sweep"
    backup = "backup"
    # `restore` rows are inserted synchronously by restore_backup AFTER the
    # operation completes — terminal-state on creation. status=succeeded
    # on pg_restore success; status=failed (with error_message populated)
    # when pg_restore raised. Never inserted at queued/running, never
    # claimed by the worker (no dispatcher registered for this kind), so
    # JobDAO.reap_orphans can't touch them. The row exists purely so the
    # jobs table tells a chronologically complete story of system-mutating
    # operations.
    restore = "restore"
    # Refits the galaxy map; docs/features/galaxy.md says when.
    galaxy_rebuild = "galaxy_rebuild"
    # Replays every stored ranking in full: docs/features/recommender.md, "The nightly refresh".
    recommender_refresh = "recommender_refresh"


class JobStatus(str, enum.Enum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"


class Job(BaseModel):
    __tablename__ = "jobs"

    kind: Mapped[JobKind] = mapped_column(Enum(JobKind), nullable=False)
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus), nullable=False, default=JobStatus.queued)

    # Per-kind schema version for `result_summary`. Runtime source of
    # truth is the JOB_KIND_VERSIONS registry in `core/job_versions.py`;
    # server_default guards against a forgotten registry write during
    # refactors.
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")

    # Nullable because system-triggered jobs (sweeps) have no requester.
    requested_by_user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Self-referential FK so seasonal_sweep can stamp the parent's id on each
    # user_scrape child it enqueues. Admin Jobs Log collapses children under
    # the parent row. ON DELETE SET NULL keeps the audit history intact if
    # the parent ever gets deleted.
    parent_job_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("jobs.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Per-kind input. user_scrape stores {"query": ..., "mal_id": ...};
    # sweeps may stash their own selection criteria. JSONB keeps the schema
    # one table instead of three near-identical tables.
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    # Free-form per-kind label; sweeps and scrapes have disjoint stages.
    stage: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # NULL until the first BFS pass returns — the frontend renders an
    # indeterminate spinner while items_total is unknown.
    items_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    items_done: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    result_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error_message: Mapped[str | None] = mapped_column(String, nullable=True)

    # Worker skips a queued job until now() >= not_before_at. Powers the
    # 20-minute pre-maintenance announcement window.
    not_before_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    requested_by: Mapped["Users | None"] = relationship("Users", lazy="raise")
    parent: Mapped["Job | None"] = relationship("Job", remote_side="Job.id", lazy="raise")

    __table_args__ = (
        # Partial: only queued rows, ordered by created_at. The worker's
        # claim query walks this index in FIFO order; the not_before_at
        # filter is applied as a recheck on the (small) result set. The
        # index excludes finished jobs entirely so it stays tiny regardless
        # of how much history accumulates.
        Index(
            "ix_jobs_queued_by_age",
            "created_at",
            postgresql_where=text("status = 'queued'"),
        ),
        # Backs count_active_for_user (per-user submission cap).
        Index("ix_jobs_user_status", "requested_by_user_id", "status"),
        # Backs JobDAO.list_admin_paginated — the Jobs Log tab's default
        # (unfiltered) view does ORDER BY created_at DESC LIMIT 50 plus a
        # matching COUNT. DESC pinned in metadata to match the migration
        # so Alembic autogenerate doesn't keep flagging drift.
        Index("ix_jobs_created_at_desc", desc("created_at")),
        # Backs JobDAO.count_user_scrapes_in_window — the daily-cap
        # check fires on every /jobs/scrape POST. Partial on user_scrape
        # so the index stays small relative to the full jobs history.
        Index(
            "ix_jobs_user_scrape_recent",
            "requested_by_user_id",
            desc("created_at"),
            postgresql_where=text("kind = 'user_scrape'"),
        ),
        # Backs `?parent_uuid=…` lookups on the admin Jobs Log when the
        # admin expands a seasonal_sweep row. Partial — >99% of jobs are
        # root rows with parent_job_id NULL, so the index only covers the
        # small minority where lookups actually fire.
        Index(
            "ix_jobs_parent_job_id",
            "parent_job_id",
            postgresql_where=text("parent_job_id IS NOT NULL"),
        ),
    )


# Expression index — defined at module scope (rather than in __table_args__)
# because the leading column is a JSONB extraction. Backs
# JobDAO.find_recent_scrape_for_query, the dedup check that fires on every
# /jobs/scrape POST.
#
# The expression is raw SQL in Postgres's OWN normalized spelling
# (`TRIM(BOTH FROM …)`, explicit `::text`) rather than the equivalent
# `func.lower(func.trim(payload["query"].astext))`. Both produce identical stored
# DDL, so this affects no SQL — it affects what autogenerate COMPARES, which is
# the reflected expression string. Anything but the normalized spelling reads as
# perpetual drift and gets a drop-and-recreate proposed on every run, so keep
# this byte-identical to `pg_get_indexdef`. The dedup query in
# `JobDAO.find_recent_scrape_for_query` is unaffected and still uses `func.*`.
Index(
    "ix_jobs_scrape_query",
    text("lower(TRIM(BOTH FROM payload ->> 'query'::text))"),
    Job.created_at.desc(),
    postgresql_where=text("kind = 'user_scrape'"),
)
