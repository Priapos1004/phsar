"""The table's own checks on a media's premiere: `alembic check` compares none, so a check dropped
from the migration chain would ship unnoticed."""

from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.anime import Anime
from app.models.media import Media, SeasonType
from tests._helpers import media_kwargs


@pytest.mark.parametrize(("premiere", "stored"), [
    ({"aired_from": date(2027, 4, 5), "anime_season_name": SeasonType.Spring, "anime_season_year": 2027}, True),
    ({"anime_season_year": 2027}, True),
    ({"anime_season_name": SeasonType.Winter, "anime_season_year": 2001}, True),
    ({}, True),
    ({"aired_from": date(2027, 1, 1), "anime_season_name": None, "anime_season_year": 2027}, False),
    ({"anime_season_name": SeasonType.Winter}, False),
], ids=["date", "year", "season", "nothing", "date-without-season", "season-without-year"])
async def test_a_premiere_is_a_date_a_season_a_year_or_nothing(db_session, premiere, stored):
    anime = Anime(mal_id=-95000, title="A-95000")
    db_session.add(anime)
    await db_session.flush()
    db_session.add(Media(**media_kwargs(anime.id, -95001, **premiere)))
    if stored:
        await db_session.flush()
    else:
        with pytest.raises(IntegrityError, match="check_"):
            await db_session.flush()
