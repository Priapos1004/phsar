"""Keep a folded listing's time

Revision ID: 358d14dbe276
Revises: d5a9e2f17c43
Create Date: 2026-12-07 18:00:00.000000

A write folded into an event moved that event's `at` to the write, an add included: an entry
listed, then moved to another list or lowered in priority within the merge window, read as
listed at the move. The watchlist page's added date undid that by taking the earlier of `at` and
`created_at`; the recommender, reading `at`, restarted the entry's age at the move
(docs/features/recommender.md, "The ranking", watchlist). An event that stays an add now keeps
its `at`, so an add's `at` is its listing for every reader.

Every add a fold had moved carries an `at` later than its `created_at`, which is when it was
first logged, so those take `created_at` back. A seeded add's `at` is its listing, earlier than
its seeding, and stays.
"""
from typing import Sequence, Union

from alembic import context, op

revision: str = "358d14dbe276"
down_revision: Union[str, None] = "d5a9e2f17c43"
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

REPAIR = "UPDATE watchlist_events SET at = created_at WHERE kind = 'added' AND at > created_at"


def upgrade() -> None:
    op.execute(LOG_FUNCTION)
    op.execute(REPAIR)


def downgrade() -> None:
    # The function as its own migration wrote it; the repaired dates stay, which the earlier
    # readers take the earlier of anyway.
    old = context.script.get_revision("d5a9e2f17c43").module
    op.execute(old.LOG_FUNCTION)
