"""Log every watch status a media reaches

Revision ID: a7c3e91f5b20
Revises: 358d14dbe276
Create Date: 2026-12-09 14:00:00.000000

`watch_events` held only completions, so a rating paused and later completed kept no trace of
its pause once updated in place, and the recommender dated the pick at the completion: a show
the row listed only because the user had already started it read as picked from the row. Each
event now carries the status the media reached and its episodes then, and a trigger on
`ratings` writes them, so no write path can skip one (docs/features/ratings.md, "Watch events
and rewatch", gives the rules).

The backfill makes the log agree with the ratings before the trigger takes over:
- every existing event is a completion, with its rating's episodes;
- events whose rating is gone are deleted, since a media's events now live and die with its
  rating through a foreign key to it;
- a completed rating whose first completion came more than a minute after it was created was
  rated before it was finished, so it starts with an on_hold event at its creation. Whether it
  was on hold or dropped is not recorded; on hold is the state that kept it watchable;
- an on_hold or dropped rating that kept its completions from before a downgrade takes the
  downgrade rule: its first completion becomes its status, the later ones go;
- an on_hold or dropped rating with no event gets one at its creation.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a7c3e91f5b20"
down_revision: Union[str, None] = "358d14dbe276"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BACKFILL = [
    """
    DELETE FROM watch_events e
     WHERE NOT EXISTS (SELECT 1 FROM ratings r WHERE r.user_id = e.user_id AND r.media_id = e.media_id)
    """,
    """
    UPDATE watch_events e SET episodes_watched = r.episodes_watched
      FROM ratings r WHERE r.user_id = e.user_id AND r.media_id = e.media_id
    """,
    """
    INSERT INTO watch_events (uuid, user_id, media_id, status, watched_at, episodes_watched)
    SELECT gen_random_uuid(), r.user_id, r.media_id, 'on_hold', r.created_at, NULL
      FROM ratings r
     WHERE r.watch_status = 'completed'
       AND (SELECT min(e.watched_at) FROM watch_events e WHERE e.user_id = r.user_id AND e.media_id = r.media_id)
           > r.created_at + interval '1 minute'
    """,
    # Every event so far is a completion, so a downgraded rating's trailing streak is its whole
    # history: the first takes the rating's status, and the completions left after it go.
    """
    UPDATE watch_events e SET status = r.watch_status
      FROM ratings r
     WHERE r.user_id = e.user_id AND r.media_id = e.media_id AND r.watch_status <> 'completed'
       AND e.id = (SELECT f.id FROM watch_events f WHERE f.user_id = e.user_id AND f.media_id = e.media_id
                    ORDER BY f.watched_at, f.id LIMIT 1)
    """,
    """
    DELETE FROM watch_events e USING ratings r
     WHERE r.user_id = e.user_id AND r.media_id = e.media_id
       AND r.watch_status <> 'completed' AND e.status = 'completed'
    """,
    """
    INSERT INTO watch_events (uuid, user_id, media_id, status, watched_at, episodes_watched)
    SELECT gen_random_uuid(), r.user_id, r.media_id, r.watch_status, r.created_at, r.episodes_watched
      FROM ratings r
     WHERE r.watch_status <> 'completed'
       AND NOT EXISTS (SELECT 1 FROM watch_events e WHERE e.user_id = r.user_id AND e.media_id = r.media_id)
    """,
]

LOG_FUNCTION = """
CREATE OR REPLACE FUNCTION watch_events_log() RETURNS trigger AS $$
DECLARE
    last watch_events%ROWTYPE;   -- the media's latest event; all NULL when it has none
    prev watch_events%ROWTYPE;   -- the event before the one a write rewrites; NULL when none
    target watch_events%ROWTYPE; -- the event a write rewrites
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.watch_status = NEW.watch_status
       AND OLD.episodes_watched IS NOT DISTINCT FROM NEW.episodes_watched THEN
        RETURN NULL;
    END IF;

    SELECT * INTO last FROM watch_events
     WHERE user_id = NEW.user_id AND media_id = NEW.media_id ORDER BY watched_at DESC, id DESC LIMIT 1;

    IF last.status = NEW.watch_status THEN
        -- A status that holds is one event: progress within it is no new state.
        UPDATE watch_events SET episodes_watched = NEW.episodes_watched, modified_at = now()
         WHERE id = last.id AND episodes_watched IS DISTINCT FROM NEW.episodes_watched;
        RETURN NULL;
    ELSIF last.status = 'completed' THEN
        -- A downgrade says it was never finished, so it can't have been rewatched either: the
        -- first completion of the trailing streak takes the new status at its own time, and the
        -- completions after it go.
        SELECT * INTO prev FROM watch_events
         WHERE user_id = NEW.user_id AND media_id = NEW.media_id AND status <> 'completed'
         ORDER BY watched_at DESC, id DESC LIMIT 1;
        SELECT * INTO target FROM watch_events
         WHERE user_id = NEW.user_id AND media_id = NEW.media_id
           AND (prev.id IS NULL OR (watched_at, id) > (prev.watched_at, prev.id))
         ORDER BY watched_at, id LIMIT 1;
        DELETE FROM watch_events
         WHERE user_id = NEW.user_id AND media_id = NEW.media_id AND (watched_at, id) > (target.watched_at, target.id);
    ELSIF NEW.watch_status <> 'completed' AND last.watched_at > now() - interval '3 days' THEN
        -- On hold and dropped swapped soon after: a correction of the latest event.
        target := last;
        SELECT * INTO prev FROM watch_events
         WHERE user_id = NEW.user_id AND media_id = NEW.media_id AND (watched_at, id) < (last.watched_at, last.id)
         ORDER BY watched_at DESC, id DESC LIMIT 1;
    ELSE
        -- A first status (with no `last`, every test above is NULL), progress to completed, or a
        -- swap past the window: a new event. Progress is never churn, so a pause and its
        -- completion stay two events however close together. A rating's first event is dated at
        -- its creation, as the backfill dates one.
        INSERT INTO watch_events (uuid, user_id, media_id, status, watched_at, episodes_watched)
        VALUES (gen_random_uuid(), NEW.user_id, NEW.media_id, NEW.watch_status,
                CASE TG_OP WHEN 'INSERT' THEN NEW.created_at ELSE now() END, NEW.episodes_watched);
        RETURN NULL;
    END IF;

    -- A rewrite back to the status before it leaves that earlier event standing alone.
    IF prev.status = NEW.watch_status THEN
        DELETE FROM watch_events WHERE id = target.id;
        UPDATE watch_events SET episodes_watched = NEW.episodes_watched, modified_at = now() WHERE id = prev.id;
    ELSE
        UPDATE watch_events SET status = NEW.watch_status, episodes_watched = NEW.episodes_watched, modified_at = now()
         WHERE id = target.id;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql
"""


def upgrade() -> None:
    # A restore of a dump older than this leaves the function behind (rules/database.md).
    op.execute("DROP TRIGGER IF EXISTS watch_events_log ON ratings")
    op.execute("DROP FUNCTION IF EXISTS watch_events_log()")
    status = postgresql.ENUM(name="watchstatus", create_type=False)
    op.add_column("watch_events", sa.Column("status", status, server_default="completed", nullable=False))
    op.alter_column("watch_events", "status", server_default=None)
    op.add_column("watch_events", sa.Column("episodes_watched", sa.Integer(), nullable=True))
    for statement in BACKFILL:
        op.execute(statement)
    op.create_foreign_key(
        "watch_events_rating_fkey", "watch_events", "ratings",
        ["user_id", "media_id"], ["user_id", "media_id"], ondelete="CASCADE",
    )
    # The rating cascades from its user and its media, so their own keys say nothing more.
    op.drop_constraint("watch_events_user_id_fkey", "watch_events", type_="foreignkey")
    op.drop_constraint("watch_events_media_id_fkey", "watch_events", type_="foreignkey")
    op.execute(LOG_FUNCTION)
    op.execute("""
        CREATE TRIGGER watch_events_log
        AFTER INSERT OR UPDATE OF watch_status, episodes_watched ON ratings
        FOR EACH ROW EXECUTE FUNCTION watch_events_log()
    """)


def downgrade() -> None:
    # Back to completions only; the pauses, and the history deleted with its ratings, stay gone.
    op.execute("DROP TRIGGER IF EXISTS watch_events_log ON ratings")
    op.execute("DROP FUNCTION IF EXISTS watch_events_log()")
    op.execute("ALTER TABLE watch_events DROP CONSTRAINT IF EXISTS watch_events_rating_fkey")
    op.create_foreign_key("watch_events_user_id_fkey", "watch_events", "users", ["user_id"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("watch_events_media_id_fkey", "watch_events", "media", ["media_id"], ["id"], ondelete="CASCADE")
    op.execute("DELETE FROM watch_events WHERE status <> 'completed'")
    op.drop_column("watch_events", "episodes_watched")
    op.drop_column("watch_events", "status")
