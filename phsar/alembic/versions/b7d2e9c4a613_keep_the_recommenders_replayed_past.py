"""Keep the recommender's replayed past per user

Revision ID: b7d2e9c4a613
Revises: e41b7c2d9a58
Create Date: 2026-12-05 12:00:00.000000

Creates `recommendation_resume`, the past each user's last ranking kept
(docs/features/recommender.md, "Serving"). It starts empty: every user's next ranking replays in
full once and keeps its past from then on.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'b7d2e9c4a613'
down_revision: Union[str, None] = 'e41b7c2d9a58'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS recommendation_resume")
    op.create_table(
        'recommendation_resume',
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('state', sa.LargeBinary(), nullable=False),
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('uuid', sa.UUID(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('modified_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id'),
        sa.UniqueConstraint('uuid'),
    )


def downgrade() -> None:
    op.drop_table('recommendation_resume')
