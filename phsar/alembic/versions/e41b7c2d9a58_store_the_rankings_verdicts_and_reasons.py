"""Store each ranked anime's verdict, tier, heading and reasons

Revision ID: e41b7c2d9a58
Revises: 8d3f6a2c1e74
Create Date: 2026-12-04 12:00:00.000000

The recommender's pooled logit gives way to the observed-over-expected model, which explains a
tile by its verdict and its reason lines rather than one reason kind. `recommendations` drops
`kind`, `ref_anime_id` and `detail` for `verdict`, `hot`, `heading` and `lines`; the exposure log
files its stretches under the heading's concept instead of the old kind, and
`recommendation_kind` is replaced by `recommendation_concept` and `recommendation_verdict`.

Every stored ranking is a cache and is deleted, its key cleared so the next read recomputes it.
The exposure log is deleted too: it held about a week and a half of the old model's rows, which
the new one's watch-through cannot read, and no kind maps onto a concept.

The downgrade deletes the new rows for the same reason, the other way round.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'e41b7c2d9a58'
down_revision: Union[str, None] = '8d3f6a2c1e74'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CONCEPTS = (
    "watchlist", "continuation", "finale", "release", "genre", "galaxy", "length", "mal",
    "predicted_score", "favourite", "hidden_gem", "next_part",
)
VERDICTS = ("recommended", "ranked", "not_recommended")
KINDS = ("continue", "watchlist", "fresh", "recent", "favourite", "popular", "explore")


def _enum(name: str) -> postgresql.ENUM:
    return postgresql.ENUM(name=name, create_type=False)


def _create_type(name: str, labels: tuple[str, ...]) -> None:
    op.execute(f"DROP TYPE IF EXISTS {name}")
    op.execute(f"CREATE TYPE {name} AS ENUM ({', '.join(repr(label) for label in labels)})")


def _clear() -> None:
    op.execute("DELETE FROM recommendation_exposure")
    op.execute("DELETE FROM recommendations")
    op.execute("UPDATE recommendation_state SET inputs_key = ''")


def upgrade() -> None:
    _clear()
    op.drop_column('recommendations', 'kind')
    op.drop_column('recommendations', 'ref_anime_id')
    op.drop_column('recommendations', 'detail')
    op.drop_column('recommendation_exposure', 'kind')
    op.execute("DROP TYPE recommendation_kind")
    _create_type("recommendation_concept", CONCEPTS)
    _create_type("recommendation_verdict", VERDICTS)
    op.add_column('recommendations', sa.Column('verdict', _enum('recommendation_verdict'), nullable=False))
    op.add_column('recommendations', sa.Column('hot', sa.Boolean(), nullable=False))
    op.add_column('recommendations', sa.Column('heading', _enum('recommendation_concept'), nullable=True))
    op.add_column('recommendations', sa.Column('lines', postgresql.JSONB(), nullable=False))
    op.add_column('recommendation_exposure', sa.Column('concept', _enum('recommendation_concept'), nullable=True))


def downgrade() -> None:
    _clear()
    op.drop_column('recommendation_exposure', 'concept')
    for column in ('lines', 'heading', 'hot', 'verdict'):
        op.drop_column('recommendations', column)
    op.execute("DROP TYPE recommendation_verdict")
    op.execute("DROP TYPE recommendation_concept")
    _create_type("recommendation_kind", KINDS)
    op.add_column('recommendations', sa.Column('kind', _enum('recommendation_kind'), nullable=False))
    op.add_column('recommendations', sa.Column(
        'ref_anime_id', sa.Integer(), sa.ForeignKey('anime.id', ondelete='SET NULL'), nullable=True,
    ))
    op.add_column('recommendations', sa.Column('detail', sa.String(), nullable=True))
    op.add_column('recommendation_exposure', sa.Column('kind', _enum('recommendation_kind'), nullable=False))
