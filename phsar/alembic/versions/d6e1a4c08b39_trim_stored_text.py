"""Trim stored text

Revision ID: d6e1a4c08b39
Revises: c3f7a1d92e58
Create Date: 2026-12-28 18:00:00.000000

Some studios carried a trailing space, as MAL sent them. The scraper now trims it. Left alone, such a
studio would sit in the studio filter beside its trimmed twin until the sweep had refreshed all its
media, which takes longest for old ones (docs/features/jobs.md). So the names are trimmed here, and
two that become equal are merged into the older studio.

No sweep rewrites a superseded split candidate's note, which started with a space, or a blacklisted
title, so both are trimmed here too. The split candidate keeps its `modified_at`, which the queue shows
as the day it was dismissed. Catalogue titles, synonyms and descriptions are left to the sweep.

The downgrade leaves the text trimmed: an older version's sweep brings the old spelling back.
"""
import unicodedata
from typing import Sequence, Union

from alembic import op

revision: str = "d6e1a4c08b39"
down_revision: Union[str, None] = "c3f7a1d92e58"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# What the scraper trims, since a studio the two trimmed differently would come back as a second one.
# Without the null byte, which Postgres refuses.
EDGE_CHARS = "".join(
    char for char in map(chr, range(1, 0x10000)) if unicodedata.category(char) in {"Zs", "Zl", "Zp", "Cc", "Cf"}
)


def _trimmed(column: str) -> str:
    return f"btrim({column}, '{EDGE_CHARS}')"


# Each studio beside the one that keeps its trimmed name.
KEPT = f"(SELECT id, min(id) OVER (PARTITION BY {_trimmed('name')}) AS keep FROM studio) AS kept"

STUDIOS = (
    f"""
    INSERT INTO media_studio (uuid, media_id, studio_id)
    SELECT gen_random_uuid(), link.media_id, kept.keep
      FROM media_studio AS link JOIN {KEPT} ON kept.id = link.studio_id
     WHERE kept.id <> kept.keep
        ON CONFLICT (media_id, studio_id) DO NOTHING
    """,
    # Takes its links along.
    f"DELETE FROM studio USING {KEPT} WHERE studio.id = kept.id AND kept.id <> kept.keep",
    f"UPDATE studio SET name = {_trimmed('name')}, modified_at = now() WHERE name <> {_trimmed('name')}",
)

SPLIT_NOTES = "UPDATE split_candidates SET notes = ltrim(notes) WHERE notes LIKE ' %'"

BLACKLIST = f"""
UPDATE media_unwanted SET title = {_trimmed('title')}, modified_at = now() WHERE title <> {_trimmed('title')}
"""


def upgrade() -> None:
    for statement in (*STUDIOS, SPLIT_NOTES, BLACKLIST):
        op.execute(statement)


def downgrade() -> None:
    pass
