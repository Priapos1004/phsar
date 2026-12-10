"""Merge watchlist churn after an old rating

Revision ID: d5a9e2f17c43
Revises: c3f8a1d6e924
Create Date: 2026-12-07 12:00:00.000000

`watchlist_events_log()` looked for a rating or watch blocking a merge from three hours before
the event *before* the one being folded into. For a long-listed entry that is its listing,
months back, so any rating of the media since then kept a remove and its re-add ten minutes
later as two events, and the recommender read the entry as freshly listed. The look-back now
starts three hours before the event being folded into, which still keeps a rating and the
removal on its rating card together (docs/features/recommender.md, "The watchlist's history").

Nothing already logged needed folding: the production log of 2026-12-07 held no removal
followed by a re-add, so only the function changes.
"""
from typing import Sequence, Union

from alembic import context, op

revision: str = "d5a9e2f17c43"
down_revision: Union[str, None] = "c3f8a1d6e924"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LOG_FUNCTION = """
CREATE OR REPLACE FUNCTION watchlist_events_log() RETURNS trigger AS $$
DECLARE
    uid integer;
    mid integer;
    present boolean;  -- the entry's state after this write
    prio integer;
    tag integer;
    last watchlist_events%ROWTYPE;
    prev watchlist_events%ROWTYPE;
    before_present boolean;  -- its state before `last`
BEGIN
    IF TG_OP = 'DELETE' THEN
        uid := OLD.user_id; mid := OLD.media_id; present := false; prio := OLD.priority; tag := OLD.tag_id;
        -- A cascade from deleting the user or the media takes their events too: log nothing,
        -- or the new row's foreign key fails the deletion.
        IF NOT EXISTS (SELECT 1 FROM users WHERE id = uid) OR NOT EXISTS (SELECT 1 FROM media WHERE id = mid) THEN
            RETURN NULL;
        END IF;
    ELSE
        uid := NEW.user_id; mid := NEW.media_id; present := true; prio := NEW.priority; tag := NEW.tag_id;
        IF TG_OP = 'UPDATE' AND OLD.priority = NEW.priority AND OLD.tag_id IS NOT DISTINCT FROM NEW.tag_id THEN
            RETURN NULL;
        END IF;
    END IF;

    SELECT * INTO last FROM watchlist_events
     WHERE user_id = uid AND media_id = mid AND at > now() - interval '3 days' ORDER BY at DESC, id DESC LIMIT 1;
    IF FOUND THEN
        -- A rating or watch from just before the event this write folds into makes both real:
        -- a watch and the removal it caused belong together. One older belongs to neither.
        IF NOT EXISTS (SELECT 1 FROM ratings WHERE user_id = uid AND media_id = mid AND modified_at >= last.at - interval '3 hours')
           AND NOT EXISTS (SELECT 1 FROM watch_events WHERE user_id = uid AND media_id = mid AND watched_at >= last.at - interval '3 hours') THEN
            SELECT * INTO prev FROM watchlist_events
             WHERE user_id = uid AND media_id = mid AND (at, id) < (last.at, last.id) ORDER BY at DESC, id DESC LIMIT 1;
            before_present := FOUND AND prev.kind <> 'removed';
            IF before_present = present AND (NOT present OR (prev.priority = prio AND prev.tag_id IS NOT DISTINCT FROM tag)) THEN
                DELETE FROM watchlist_events WHERE id = last.id;
            ELSE
                UPDATE watchlist_events SET
                    kind = (CASE WHEN NOT before_present THEN 'added' WHEN present THEN 'changed' ELSE 'removed' END)::watchlist_event_kind,
                    priority = CASE WHEN present THEN prio ELSE prev.priority END,
                    tag_id = CASE WHEN present THEN tag ELSE prev.tag_id END,
                    at = now(),
                    modified_at = now()
                WHERE id = last.id;
            END IF;
            RETURN NULL;
        END IF;
    END IF;

    INSERT INTO watchlist_events (uuid, user_id, media_id, kind, priority, tag_id, at)
    VALUES (gen_random_uuid(), uid, mid,
            (CASE TG_OP WHEN 'INSERT' THEN 'added' WHEN 'UPDATE' THEN 'changed' ELSE 'removed' END)::watchlist_event_kind,
            prio, tag, now());
    RETURN NULL;
END;
$$ LANGUAGE plpgsql
"""

def upgrade() -> None:
    op.execute(LOG_FUNCTION)


def downgrade() -> None:
    # The function as its own migration wrote it, which stays frozen.
    old = context.script.get_revision("4b7e1c9d2a60").module
    op.execute(old.LOG_FUNCTION.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
