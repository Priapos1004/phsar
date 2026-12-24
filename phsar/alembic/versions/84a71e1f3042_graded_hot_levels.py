"""Graded hot levels, and why each anime reads hot

Revision ID: 84a71e1f3042
Revises: e2b9c7d4a1f8
Create Date: 2026-12-24 18:00:00.000000

`recommend_hot` was on or off; it becomes a level (docs/features/recommender.md, "The hot
tier"). On becomes `all` and off `none`, which is what
each meant, and the settings' history is rewritten the same way, so the audit reads one kind of
value across it. ALTER ... TYPE fires no row trigger, so the rewrite logs nothing new.

A stored tile's `hot`, which meant held back in the hot tier, becomes `held`, beside a new `hot`:
the reasons it reads hot. The hot log's stretches gain their reasons and finale. Stretches
opened before this revision keep neither: no level but on or off was in force then, and those
two read neither.

The downgrade maps `all` to true and every other level to false, so a threshold level is lost.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "84a71e1f3042"
down_revision: Union[str, None] = "e2b9c7d4a1f8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Each touches only the values of the kind it maps from, so running one twice changes nothing.
EVENTS = """
UPDATE user_settings_events
   SET value = CASE WHEN value = 'true'::jsonb THEN '"all"'::jsonb ELSE '"none"'::jsonb END,
       modified_at = now()
 WHERE setting = 'recommend_hot' AND jsonb_typeof(value) = 'boolean'
"""

EVENTS_BACK = """
UPDATE user_settings_events
   SET value = CASE WHEN value = '"all"'::jsonb THEN 'true'::jsonb ELSE 'false'::jsonb END,
       modified_at = now()
 WHERE setting = 'recommend_hot' AND jsonb_typeof(value) = 'string'
"""


def upgrade() -> None:
    # A restore of a dump older than this leaves them behind (rules/database.md).
    op.execute("DROP TYPE IF EXISTS hotsetting")
    op.execute("DROP TYPE IF EXISTS hot_reason")
    op.execute(
        "CREATE TYPE hotsetting AS ENUM ('all', 'airing', 'finale_7_days', 'finale_3_days', 'finale_1_day', 'none')"
    )
    op.execute("CREATE TYPE hot_reason AS ENUM ('airing', 'soon')")
    op.execute("ALTER TABLE user_settings ALTER COLUMN recommend_hot DROP DEFAULT")
    op.execute(
        "ALTER TABLE user_settings ALTER COLUMN recommend_hot TYPE hotsetting"
        " USING CASE WHEN recommend_hot THEN 'all'::hotsetting ELSE 'none'::hotsetting END"
    )
    op.execute("ALTER TABLE user_settings ALTER COLUMN recommend_hot SET DEFAULT 'all'")
    op.execute(EVENTS)
    op.execute("ALTER TABLE recommendations RENAME COLUMN hot TO held")
    op.execute("ALTER TABLE recommendations ADD COLUMN hot hot_reason[] NOT NULL DEFAULT '{}'")
    op.execute("ALTER TABLE recommendation_hot ADD COLUMN reasons hot_reason[] NOT NULL DEFAULT '{}'")
    op.execute("ALTER TABLE recommendation_hot ADD COLUMN finale date")


def downgrade() -> None:
    op.execute("ALTER TABLE recommendation_hot DROP COLUMN finale")
    op.execute("ALTER TABLE recommendation_hot DROP COLUMN reasons")
    op.execute("ALTER TABLE recommendations DROP COLUMN hot")
    op.execute("ALTER TABLE recommendations RENAME COLUMN held TO hot")
    op.execute(EVENTS_BACK)
    op.execute("ALTER TABLE user_settings ALTER COLUMN recommend_hot DROP DEFAULT")
    op.execute("ALTER TABLE user_settings ALTER COLUMN recommend_hot TYPE boolean USING recommend_hot = 'all'")
    op.execute("ALTER TABLE user_settings ALTER COLUMN recommend_hot SET DEFAULT true")
    op.execute("DROP TYPE hot_reason")
    op.execute("DROP TYPE hotsetting")
