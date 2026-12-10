"""Refresh the recommender nightly, and log the row's exposure on read

Revision ID: c3f8a1d6e924
Revises: b7d2e9c4a613
Create Date: 2026-12-05 18:00:00.000000

Adds `recommender_refresh` to the JobKind enum, the nightly job that replays every stored
ranking in full, and moves the Home row's exposure log from the recompute to the first read of
each ranking (docs/features/recommender.md, "Serving"): `recommendation_state.exposed` says
whether the stored ranking's row has been logged.

A stretch kept its end and whether it was still in the row in `modified_at` until now, which any
update to the row moves. It gains its own: `last_seen_at`, and `open` with a partial unique index
allowing one open stretch per anime.

Every recompute logged the row of the ranking it stored until now, so the backfill marks every
stored ranking logged, and opens the latest stretch of each anime in the stored ranking's Home
row; `last_seen_at` is the stretch's `modified_at`. The next ranking's stretches carry on from
them rather than reopening every anime in the row.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c3f8a1d6e924"
down_revision: Union[str, None] = "b7d2e9c4a613"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # IF NOT EXISTS makes a retry after a partially-applied migration safe; the value is
    # not used in this transaction, which is what lets ADD VALUE run inside it.
    op.execute("ALTER TYPE jobkind ADD VALUE IF NOT EXISTS 'recommender_refresh' AFTER 'galaxy_rebuild'")
    op.add_column("recommendation_state", sa.Column("exposed", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.alter_column("recommendation_state", "exposed", server_default=None)
    op.add_column("recommendation_exposure", sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("recommendation_exposure", sa.Column("open", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.alter_column("recommendation_exposure", "open", server_default=None)
    # The Home row as `RecommendationDAO` reads it: the first 25 Recommended outside the hot tier.
    op.execute(
        "UPDATE recommendation_exposure e SET last_seen_at = e.modified_at, open = e.id IN ("
        "SELECT max(m.id) FROM recommendation_exposure m JOIN ("
        "SELECT user_id, anime_id, row_number() OVER (PARTITION BY user_id ORDER BY rank) AS n "
        "FROM recommendations WHERE verdict = 'recommended' AND NOT hot"
        ") r ON r.user_id = m.user_id AND r.anime_id = m.anime_id AND r.n <= 25 "
        "GROUP BY m.user_id, m.anime_id)"
    )
    op.alter_column("recommendation_exposure", "last_seen_at", nullable=False)
    op.create_index(
        "uq_recommendation_exposure_open", "recommendation_exposure", ["user_id", "anime_id"],
        unique=True, postgresql_where=sa.text("open"),
    )


def downgrade() -> None:
    op.drop_index("uq_recommendation_exposure_open", table_name="recommendation_exposure")
    op.drop_column("recommendation_exposure", "open")
    op.drop_column("recommendation_exposure", "last_seen_at")
    op.drop_column("recommendation_state", "exposed")
    # Postgres has no ALTER TYPE ... DROP VALUE: recreate the enum and re-cast the column.
    # A leftover recommender_refresh row would block the cast, and its kind is gone anyway.
    # The partial indexes' predicates compare `kind` to a literal of the old type, which
    # blocks the re-cast: drop them around the cast and rebuild them as they were.
    op.execute("DELETE FROM jobs WHERE kind = 'recommender_refresh'")
    op.execute("DROP INDEX IF EXISTS ix_jobs_user_scrape_recent")
    op.execute("DROP INDEX IF EXISTS ix_jobs_scrape_query")
    op.execute("ALTER TYPE jobkind RENAME TO jobkind_old")
    op.execute(
        "CREATE TYPE jobkind AS ENUM "
        "('user_scrape', 'update_sweep', 'seasonal_sweep', 'upcoming_sweep', 'backup', 'restore', "
        "'galaxy_rebuild')"
    )
    op.execute("ALTER TABLE jobs ALTER COLUMN kind TYPE jobkind USING kind::text::jobkind")
    op.execute("DROP TYPE jobkind_old")
    op.execute(
        "CREATE INDEX ix_jobs_user_scrape_recent ON jobs (requested_by_user_id, created_at DESC) "
        "WHERE kind = 'user_scrape'"
    )
    op.execute(
        "CREATE INDEX ix_jobs_scrape_query ON jobs (lower(trim(payload ->> 'query')), created_at DESC) "
        "WHERE kind = 'user_scrape'"
    )
