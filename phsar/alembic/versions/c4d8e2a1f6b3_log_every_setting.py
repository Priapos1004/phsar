"""Log every setting a user reaches

Revision ID: c4d8e2a1f6b3
Revises: b81f4c2e9d07
Create Date: 2026-12-10 18:00:00.000000

The recommender's audit asks whether the Home row could have offered a pick, which depends on
the user's hot setting when it was made, and only the current setting was stored. A trigger on
`user_settings` now logs every setting a user reaches (docs/features/recommender.md, "The
settings' history", gives the rules). Each user's settings are seeded as found, so the history
starts here.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c4d8e2a1f6b3"
down_revision: Union[str, None] = "b81f4c2e9d07"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# `user_settings` columns that are no setting.
NOT_SETTINGS = "('id', 'uuid', 'created_at', 'modified_at', 'user_id')"

SEED = f"""
INSERT INTO user_settings_events (uuid, user_id, setting, value, at)
SELECT gen_random_uuid(), s.user_id, e.key, e.value, now()
  FROM user_settings s, jsonb_each(to_jsonb(s)) e
 WHERE e.key NOT IN {NOT_SETTINGS}
"""

LOG_FUNCTION = f"""
CREATE OR REPLACE FUNCTION user_settings_events_log() RETURNS trigger AS $$
DECLARE
    was jsonb := CASE TG_OP WHEN 'UPDATE' THEN to_jsonb(OLD) ELSE '{{}}'::jsonb END;
    k text;
    v jsonb;
    last user_settings_events%ROWTYPE;
    prev user_settings_events%ROWTYPE;
BEGIN
    FOR k, v IN SELECT * FROM jsonb_each(to_jsonb(NEW)) LOOP
        CONTINUE WHEN k IN {NOT_SETTINGS} OR v IS NOT DISTINCT FROM (was -> k);
        -- Hot is logged exactly: the audit reads the setting each pick was made under.
        IF k <> 'recommend_hot' THEN
            SELECT * INTO last FROM user_settings_events
             WHERE user_id = NEW.user_id AND setting = k ORDER BY at DESC, id DESC LIMIT 1;
            IF last.at > now() - interval '1 day' THEN
                SELECT * INTO prev FROM user_settings_events
                 WHERE user_id = NEW.user_id AND setting = k AND (at, id) < (last.at, last.id)
                 ORDER BY at DESC, id DESC LIMIT 1;
                IF prev.value = v THEN  -- back where it was: the change leaves nothing
                    DELETE FROM user_settings_events WHERE id = last.id;
                ELSE
                    UPDATE user_settings_events SET value = v, at = now(), modified_at = now() WHERE id = last.id;
                END IF;
                CONTINUE;
            END IF;
        END IF;
        INSERT INTO user_settings_events (uuid, user_id, setting, value, at)
        VALUES (gen_random_uuid(), NEW.user_id, k, v, now());
    END LOOP;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql
"""


def upgrade() -> None:
    # A restore of a dump older than this leaves them behind (rules/database.md).
    op.execute("DROP TRIGGER IF EXISTS user_settings_events_log ON user_settings")
    op.execute("DROP FUNCTION IF EXISTS user_settings_events_log()")
    op.execute("DROP TABLE IF EXISTS user_settings_events")
    op.create_table(
        "user_settings_events",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("setting", sa.String(), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("uuid", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("modified_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("uuid"),
    )
    op.create_index(
        "ix_user_settings_events_user_setting_at", "user_settings_events", ["user_id", "setting", "at"], unique=False,
    )
    op.execute(SEED)
    op.execute(LOG_FUNCTION)
    op.execute("""
        CREATE TRIGGER user_settings_events_log AFTER INSERT OR UPDATE ON user_settings
        FOR EACH ROW EXECUTE FUNCTION user_settings_events_log()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS user_settings_events_log ON user_settings")
    op.execute("DROP FUNCTION IF EXISTS user_settings_events_log()")
    op.drop_index("ix_user_settings_events_user_setting_at", table_name="user_settings_events")
    op.drop_table("user_settings_events")
