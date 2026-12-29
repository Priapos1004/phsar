"""Keep a bare premiere year a year

Revision ID: 5b0d9e63c7f2
Revises: 84a71e1f3042
Create Date: 2026-12-26 18:00:00.000000

MAL gives some premieres only as a year ("2027"). They were stored as January 1st, in Winter,
which MAL never said. A bare year is now the season year alone, with neither a date nor a
season name, so the old both-or-none check gives way to two: a season name has a year, and a date
has a season.

No column told a padded January 1st from a real one, so MAL was asked for all of them on
2026-12-26. TRUE_JANUARY_FIRST are the ones it dates to January 1st itself (one, 44104, to
January 2011); every other one becomes its year. A date among those that MAL has since filled in
comes back with the row's next refresh. It couldn't wait for the sweep: the year begins days
later, and with it most of these would have shown as new this season.

`user_visible_media` is emptied, for the boot to refill: a bare year orders after its year's
seasons, where these sat before them, so a stored spoiler frontier may be out of date.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "5b0d9e63c7f2"
down_revision: Union[str, None] = "84a71e1f3042"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TRUE_JANUARY_FIRST = (
    801, 1862, 2747, 8767, 10075, 15649, 27939, 38075, 41063, 41612, 41782, 44104, 52735, 53919, 57613, 59031, 60541,
    60569, 60822, 61964, 62143, 63426, 65451,
)

# 23585 keeps its Winter: MAL names that season itself, beside a bare year.
TO_YEAR = f"""
UPDATE media
   SET aired_from = NULL,
       anime_season_year = extract(year FROM aired_from),
       anime_season_name = CASE WHEN mal_id = 23585 THEN anime_season_name END,
       modified_at = now()
 WHERE extract(doy FROM aired_from) = 1 AND mal_id NOT IN {TRUE_JANUARY_FIRST}
"""

# Not a season MAL names without a date, which the old check took as well.
BACK_TO_JANUARY = """
UPDATE media
   SET aired_from = make_date(anime_season_year, 1, 1), anime_season_name = 'Winter', modified_at = now()
 WHERE anime_season_year IS NOT NULL AND aired_from IS NULL AND (anime_season_name IS NULL OR mal_id = 23585)
"""


def upgrade() -> None:
    op.drop_constraint("check_season_parts_both_or_none", "media", type_="check")
    op.execute(TO_YEAR)
    op.create_check_constraint(
        "check_season_name_has_year", "media", "anime_season_name IS NULL OR anime_season_year IS NOT NULL",
    )
    op.create_check_constraint(
        "check_aired_from_has_season", "media", "aired_from IS NULL OR anime_season_name IS NOT NULL",
    )
    op.execute("DELETE FROM user_visible_media")


def downgrade() -> None:
    op.drop_constraint("check_aired_from_has_season", "media", type_="check")
    op.drop_constraint("check_season_name_has_year", "media", type_="check")
    op.execute(BACK_TO_JANUARY)
    op.create_check_constraint(
        "check_season_parts_both_or_none", "media",
        "(anime_season_name IS NULL AND anime_season_year IS NULL) "
        "OR (anime_season_name IS NOT NULL AND anime_season_year IS NOT NULL)",
    )
    op.execute("DELETE FROM user_visible_media")
