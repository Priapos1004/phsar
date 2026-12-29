"""Drop the candidates' notes

Revision ID: e7c2b9f40a16
Revises: d6e1a4c08b39
Create Date: 2026-12-28 23:30:00.000000

A pending split that a changed one replaced was dismissed and marked "[auto-superseded]" in `notes`. It
read as a decision nobody had made, and kept its clusters from being raised again. Such a row is now
deleted when it is replaced, so the marked ones are deleted here, except a row that was then split all
the same: an executed split marked its own row when its source held another one. That was the column's
only use, and nothing ever wrote the merge candidates' one, so both go. The downgrade brings the
columns back empty and the rows not at all.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e7c2b9f40a16"
down_revision: Union[str, None] = "d6e1a4c08b39"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("DELETE FROM split_candidates WHERE notes = '[auto-superseded]' AND status = 'dismissed'")
    op.drop_column("split_candidates", "notes")
    op.drop_column("merge_candidates", "notes")


def downgrade() -> None:
    op.add_column("merge_candidates", sa.Column("notes", sa.String(), nullable=True))
    op.add_column("split_candidates", sa.Column("notes", sa.String(), nullable=True))
