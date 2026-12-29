"""The table's own checks on a media's premiere and end: `alembic check` compares none, so a check
dropped from the migration chain would ship unnoticed."""

from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.anime import Anime
from app.models.media import Media, SeasonType
from tests._helpers import media_kwargs


@pytest.mark.parametrize(("columns", "stored"), [
    ({"aired_from": date(2027, 4, 5), "anime_season_name": SeasonType.Spring, "anime_season_year": 2027}, True),
    ({"anime_season_year": 2027}, True),
    ({"anime_season_name": SeasonType.Winter, "anime_season_year": 2001}, True),
    ({}, True),
    ({"aired_from": date(2027, 1, 1), "anime_season_name": None, "anime_season_year": 2027}, False),
    ({"anime_season_name": SeasonType.Winter}, False),
    ({"aired_to": date(2027, 3, 28)}, True),
    ({"aired_to_year": 2027}, True),
    ({"aired_to": date(2027, 3, 28), "aired_to_year": 2027}, False),
    ({"aired_to_year": 27}, False),
    ({"aired_to_year": 20277}, False),
], ids=[
    "date", "year", "season", "nothing", "date-without-season", "season-without-year",
    "end-date", "end-year", "end-both", "end-below-range", "end-above-range",
])
async def test_a_premiere_and_an_end_are_as_much_as_mal_gives(db_session, columns, stored):
    anime = Anime(mal_id=-95000, title="A-95000")
    db_session.add(anime)
    await db_session.flush()
    db_session.add(Media(**media_kwargs(anime.id, -95001, **columns)))
    if stored:
        await db_session.flush()
    else:
        with pytest.raises(IntegrityError, match="check_"):
            await db_session.flush()
