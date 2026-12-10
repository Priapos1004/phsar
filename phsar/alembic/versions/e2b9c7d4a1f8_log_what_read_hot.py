"""Log what read hot

Revision ID: e2b9c7d4a1f8
Revises: c4d8e2a1f6b3
Create Date: 2026-12-10 20:00:00.000000

The recommender's audit counts a pick only when the Home row could have offered it, and with
`recommend_hot` off the row leaves out what reads hot. Each stored ranking now logs the anime it
read hot (docs/features/recommender.md, "The hot log"; why not air dates:
compound-docs/2026-11-12-v0.16.6-recommender.md).

Seeded from the stored rankings' hot tier, the anime hot under `recommend_hot` off. A user with
hot on starts empty, and their hot verdicts only count once they turn it off, which stores a
ranking that logs them.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e2b9c7d4a1f8"
down_revision: Union[str, None] = "c4d8e2a1f6b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SEED = """
INSERT INTO recommendation_hot (uuid, user_id, anime_id)
SELECT gen_random_uuid(), user_id, anime_id FROM recommendations WHERE hot
"""


def upgrade() -> None:
    # A restore of a dump older than this leaves it behind (rules/database.md).
    op.execute("DROP TABLE IF EXISTS recommendation_hot")
    op.create_table(
        "recommendation_hot",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("anime_id", sa.Integer(), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("uuid", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("modified_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["anime_id"], ["anime.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("uuid"),
    )
    op.create_index("ix_recommendation_hot_user_anime", "recommendation_hot", ["user_id", "anime_id"], unique=False)
    op.create_index(
        "uq_recommendation_hot_open", "recommendation_hot", ["user_id", "anime_id"], unique=True,
        postgresql_where=sa.text("closed_at IS NULL"),
    )
    op.execute(SEED)


def downgrade() -> None:
    op.drop_table("recommendation_hot")
