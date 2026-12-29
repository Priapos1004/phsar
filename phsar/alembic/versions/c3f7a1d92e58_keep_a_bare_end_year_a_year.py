"""Keep a bare end year a year

Revision ID: c3f7a1d92e58
Revises: 5b0d9e63c7f2
Create Date: 2026-12-28 12:00:00.000000

MAL gives some end dates only as a year ("2027"). They were stored as January 1st, so a show read
as ending that day, and some had ended before they started. Such an end now goes to its own column
and leaves the date empty.

As for the premieres in 5b0d9e63c7f2, no column told a padded January 1st from a real one, so MAL
was asked for all of them on 2026-12-26. TRUE_JANUARY_FIRST are the ones it dates to January 1st
itself; every other one becomes its year. The sweep would have taken months to reach them all: most
finished long ago, so they are rarely refreshed.

`ix_media_main_aired_from` loses its third column, which no query reads.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c3f7a1d92e58"
down_revision: Union[str, None] = "5b0d9e63c7f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TRUE_JANUARY_FIRST = (
    1862, 10075, 27939, 37033, 40784, 41063, 41612, 41782, 59031, 59246, 60986, 61964, 63000,
)

TO_YEAR = f"""
UPDATE media
   SET aired_to = NULL, aired_to_year = extract(year FROM aired_to), modified_at = now()
 WHERE extract(doy FROM aired_to) = 1 AND mal_id NOT IN {TRUE_JANUARY_FIRST}
"""

BACK_TO_JANUARY = """
UPDATE media
   SET aired_to = make_date(aired_to_year, 1, 1), aired_to_year = NULL, modified_at = now()
 WHERE aired_to_year IS NOT NULL
"""


def upgrade() -> None:
    op.add_column("media", sa.Column("aired_to_year", sa.Integer(), nullable=True))
    op.execute(TO_YEAR)
    op.create_check_constraint("check_one_aired_to", "media", "aired_to IS NULL OR aired_to_year IS NULL")
    op.create_check_constraint(
        "check_aired_to_year_4_digits", "media", "aired_to_year >= 1900 AND aired_to_year <= 2200",
    )
    op.drop_index("ix_media_main_aired_from", table_name="media")
    op.create_index("ix_media_anime_id_relation_type", "media", ["anime_id", "relation_type"])


def downgrade() -> None:
    op.drop_index("ix_media_anime_id_relation_type", table_name="media")
    op.create_index("ix_media_main_aired_from", "media", ["anime_id", "relation_type", "aired_from"])
    op.drop_constraint("check_aired_to_year_4_digits", "media", type_="check")
    op.drop_constraint("check_one_aired_to", "media", type_="check")
    op.execute(BACK_TO_JANUARY)
    op.drop_column("media", "aired_to_year")
