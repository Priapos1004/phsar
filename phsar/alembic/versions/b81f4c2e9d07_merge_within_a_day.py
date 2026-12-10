"""Merge within a day

Revision ID: b81f4c2e9d07
Revises: a7c3e91f5b20
Create Date: 2026-12-10 14:00:00.000000

Both history triggers merged a write into the latest event within three days of it: the
watchlist's churn, and an on hold ↔ dropped swap on a rating. Both now merge within a day
(measurement: compound-docs/2026-11-12-v0.16.6-recommender.md, "Serving, the log and the
audit"). Each function is its own migration's with only the window changed; the rows already
merged stay as they are.
"""
from typing import Sequence, Union

from alembic import context, op

revision: str = "b81f4c2e9d07"
down_revision: Union[str, None] = "a7c3e91f5b20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

WATCHLIST_LOG_FUNCTION = """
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
     WHERE user_id = uid AND media_id = mid AND at > now() - interval '1 day' ORDER BY at DESC, id DESC LIMIT 1;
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
                    -- An add keeps its listing: every reader takes an add's `at` as when it was listed.
                    at = CASE WHEN before_present THEN now() ELSE last.at END,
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

WATCH_EVENTS_LOG_FUNCTION = """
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
    ELSIF NEW.watch_status <> 'completed' AND last.watched_at > now() - interval '1 day' THEN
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
    op.execute(WATCHLIST_LOG_FUNCTION)
    op.execute(WATCH_EVENTS_LOG_FUNCTION)


def downgrade() -> None:
    # Each function as the migration that last wrote it.
    for previous in ("358d14dbe276", "a7c3e91f5b20"):
        op.execute(context.script.get_revision(previous).module.LOG_FUNCTION)
