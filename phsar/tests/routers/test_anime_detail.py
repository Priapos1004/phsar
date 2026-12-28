import uuid
from datetime import date

import pytest

from app.models.anime import Anime
from app.models.genre import Genre, GenreType
from app.models.media import Media, MediaType, RelationType, SeasonType
from app.models.media_genre import MediaGenre
from app.models.media_studio import MediaStudio
from app.models.studio import Studio
from app.services import recommender_service
from tests._helpers import media_kwargs


@pytest.fixture
async def anime_for_detail(db_session):
    """Create an anime with 3 media for detail page tests."""
    genre_action = Genre(name="DetailAction", genre_type=GenreType.Genres)
    genre_comedy = Genre(name="DetailComedy", genre_type=GenreType.Genres)
    studio = Studio(name="DetailStudio")
    db_session.add_all([genre_action, genre_comedy, studio])
    await db_session.flush()

    anime = Anime(
        mal_id=88001, title="Detail Test Anime",
        name_eng="Detail Test English", name_jap="Detail Test Japanese",
        other_names=["DTA", "Detail Alt"],
        description="A detailed test anime description.",
        cover_image="https://example.com/cover.jpg",
    )
    db_session.add(anime)
    await db_session.flush()

    media_s1 = Media(**media_kwargs(
        anime.id, 88101,
        title="Detail S1", scored_by=4000,
        score=8.5, episodes=12, duration_seconds=1440,
        anime_season_name=SeasonType.Spring, anime_season_year=2020,
        age_rating="PG-13 - Teens 13 or older",
    ))
    media_s2 = Media(**media_kwargs(
        anime.id, 88102,
        title="Detail S2", scored_by=3000,
        score=9.0, episodes=12, duration_seconds=1440,
        airing_status="Currently Airing",
        anime_season_name=SeasonType.Fall, anime_season_year=2021,
        age_rating="PG-13 - Teens 13 or older",
    ))
    media_movie = Media(**media_kwargs(
        anime.id, 88103,
        title="Detail Movie",
        media_type=MediaType.Movie,
        relation_type=RelationType.SideStory,
        scored_by=1000,
        score=7.0, episodes=1, duration_seconds=7200,
        airing_status="Not yet aired",
        age_rating="R - 17+ (violence & profanity)",
    ))
    db_session.add_all([media_s1, media_s2, media_movie])
    await db_session.flush()

    # Action on S1 + S2 (2/3 majority), Comedy on Movie only (1/3)
    db_session.add(MediaGenre(media_id=media_s1.id, genre_id=genre_action.id))
    db_session.add(MediaGenre(media_id=media_s2.id, genre_id=genre_action.id))
    db_session.add(MediaGenre(media_id=media_movie.id, genre_id=genre_comedy.id))

    # Studio on S1
    db_session.add(MediaStudio(media_id=media_s1.id, studio_id=studio.id))
    await db_session.flush()

    return {"anime": anime, "s1": media_s1, "s2": media_s2, "movie": media_movie}


async def test_get_anime_detail(client, user_auth_headers, anime_for_detail):
    anime = anime_for_detail["anime"]
    response = await client.get(f"/media/anime?anime_uuid={anime.uuid}", headers=user_auth_headers)

    assert response.status_code == 200
    data = response.json()

    # Core fields
    assert data["uuid"] == str(anime.uuid)
    assert data["title"] == "Detail Test Anime"
    assert data["name_eng"] == "Detail Test English"
    assert data["name_jap"] == "Detail Test Japanese"
    assert data["other_names"] == ["DTA", "Detail Alt"]
    assert data["description"] == "A detailed test anime description."
    assert data["cover_image"] == "https://example.com/cover.jpg"


async def test_anime_detail_aggregated_values(client, user_auth_headers, anime_for_detail):
    anime = anime_for_detail["anime"]
    response = await client.get(f"/media/anime?anime_uuid={anime.uuid}", headers=user_auth_headers)
    data = response.json()

    # avg score is over Main entries only (S1 + S2); the SideStory Movie (7.0) is
    # excluded: (8.5 + 9.0) / 2 = 8.75
    assert data["avg_score"] == pytest.approx(8.75, abs=0.01)
    # avg scored_by over Main only: (4000 + 3000) / 2 = 3500
    assert data["avg_scored_by"] == pytest.approx(3500, abs=1)
    # total episodes still span ALL media: 12 + 12 + 1 = 25
    assert data["total_episodes"] == 25


async def test_anime_detail_genres_majority(client, user_auth_headers, anime_for_detail):
    anime = anime_for_detail["anime"]
    response = await client.get(f"/media/anime?anime_uuid={anime.uuid}", headers=user_auth_headers)
    data = response.json()

    # Action on 2/3 = majority, Comedy on 1/3 = not majority
    assert "DetailAction" in data["genres"]
    assert "DetailComedy" not in data["genres"]


async def test_anime_detail_studios(client, user_auth_headers, anime_for_detail):
    anime = anime_for_detail["anime"]
    response = await client.get(f"/media/anime?anime_uuid={anime.uuid}", headers=user_auth_headers)
    data = response.json()

    assert "DetailStudio" in data["studios"]


async def test_anime_detail_airing_status(client, user_auth_headers, anime_for_detail):
    """Has Currently Airing + Not yet aired → status=Currently Airing, has_upcoming=True."""
    anime = anime_for_detail["anime"]
    response = await client.get(f"/media/anime?anime_uuid={anime.uuid}", headers=user_auth_headers)
    data = response.json()

    assert data["airing_status"] == "Currently Airing"
    assert data["has_upcoming"] is True


async def test_anime_detail_season_range(client, user_auth_headers, anime_for_detail):
    anime = anime_for_detail["anime"]
    response = await client.get(f"/media/anime?anime_uuid={anime.uuid}", headers=user_auth_headers)
    data = response.json()

    assert data["season_start"] == "Spring 2020"
    assert data["season_end"] == "Fall 2021"


@pytest.mark.parametrize(("seasons", "expected"), [
    ([(SeasonType.Fall, 2020), (None, 2027)], ("Fall 2020", "2027")),
    # A year with a known season adds nothing to it.
    ([(SeasonType.Fall, 2027), (None, 2027)], ("Fall 2027", None)),
    ([(SeasonType.Winter, 2012), (SeasonType.Fall, 2012), (None, 2012)], ("Winter 2012", "Fall 2012")),
    ([(None, 2012), (SeasonType.Fall, 2012), (None, 2014)], ("Fall 2012", "2014")),
    ([(None, 2027)], ("2027", None)),
    ([(None, None)], (None, None)),
])
async def test_anime_detail_season_range_keeps_a_bare_year(client, user_auth_headers, db_session, seasons, expected):
    anime = Anime(mal_id=88600, title="BareYearRange")
    db_session.add(anime)
    await db_session.flush()
    db_session.add_all([
        Media(**media_kwargs(anime.id, 88610 + i, anime_season_name=name, anime_season_year=year))
        for i, (name, year) in enumerate(seasons)
    ])
    await db_session.flush()

    data = (await client.get(f"/media/anime?anime_uuid={anime.uuid}", headers=user_auth_headers)).json()
    assert (data["season_start"], data["season_end"]) == expected


async def test_anime_detail_avg_includes_alt_excludes_side(client, user_auth_headers, db_session):
    """Displayed avg score/votes cover Main + AlternativeVersion; side stories are
    excluded even when they carry the most votes."""
    anime = Anime(mal_id=88500, title="AltDisplayAnime")
    db_session.add(anime)
    await db_session.flush()
    db_session.add_all([
        Media(**media_kwargs(anime.id, 88511, score=8.0, scored_by=1000)),  # Main (default)
        Media(**media_kwargs(
            anime.id, 88512, score=9.0, scored_by=3000,
            relation_type=RelationType.AlternativeVersion,
        )),
        Media(**media_kwargs(
            anime.id, 88513, score=5.0, scored_by=10000,
            relation_type=RelationType.SideStory,
        )),
    ])
    await db_session.flush()

    data = (await client.get(f"/media/anime?anime_uuid={anime.uuid}", headers=user_auth_headers)).json()
    # (8.0 + 9.0) / 2 — the high-vote SideStory (5.0) is excluded.
    assert data["avg_score"] == pytest.approx(8.5, abs=0.01)
    assert data["avg_scored_by"] == pytest.approx(2000, abs=1)


async def test_anime_detail_score_top_percent(client, user_auth_headers, anime_for_detail):
    """A scored anime always gets a top-N% rank in [1, 100]."""
    anime = anime_for_detail["anime"]
    response = await client.get(f"/media/anime?anime_uuid={anime.uuid}", headers=user_auth_headers)
    data = response.json()

    assert data["score_top_percent"] is not None
    assert 1 <= data["score_top_percent"] <= 100


async def test_anime_detail_media_list(client, user_auth_headers, anime_for_detail):
    anime = anime_for_detail["anime"]
    response = await client.get(f"/media/anime?anime_uuid={anime.uuid}", headers=user_auth_headers)
    data = response.json()

    assert len(data["media"]) == 3
    titles = {m["title"] for m in data["media"]}
    assert titles == {"Detail S1", "Detail S2", "Detail Movie"}


async def test_anime_detail_media_items_have_genres(client, user_auth_headers, anime_for_detail):
    anime = anime_for_detail["anime"]
    response = await client.get(f"/media/anime?anime_uuid={anime.uuid}", headers=user_auth_headers)
    data = response.json()

    s1 = next(m for m in data["media"] if m["title"] == "Detail S1")
    assert "DetailAction" in s1["genres"]
    assert "DetailStudio" in s1["studios"]


async def test_anime_detail_not_found(client, user_auth_headers):
    fake_uuid = uuid.uuid4()
    response = await client.get(f"/media/anime?anime_uuid={fake_uuid}", headers=user_auth_headers)
    assert response.status_code == 404


async def test_anime_detail_unauthorized(client, anime_for_detail):
    anime = anime_for_detail["anime"]
    response = await client.get(f"/media/anime?anime_uuid={anime.uuid}")
    assert response.status_code == 401


async def test_anime_detail_restricted_user(client, restricted_user_auth_headers, anime_for_detail):
    anime = anime_for_detail["anime"]
    response = await client.get(f"/media/anime?anime_uuid={anime.uuid}", headers=restricted_user_auth_headers)
    assert response.status_code == 200
    assert response.json()["title"] == "Detail Test Anime"


async def test_anime_detail_media_carry_their_air_dates(client, user_auth_headers, db_session):
    """The hero's airing badge reads each media's own dates: its "until" and its tooltip's
    estimate (`AiringStatusBadge`)."""
    anime = Anime(mal_id=88200, title="Air Dates Anime")
    db_session.add(anime)
    await db_session.flush()
    db_session.add_all([
        Media(**media_kwargs(anime.id, 88201, airing_status="Currently Airing",
            aired_from=date(2026, 7, 3), aired_to=date(2026, 9, 21))),
        Media(**media_kwargs(anime.id, 88202, airing_status="Currently Airing", aired_to_year=2027)),
    ])
    await db_session.flush()

    response = await client.get(f"/media/anime?anime_uuid={anime.uuid}", headers=user_auth_headers)

    assert {(m["aired_from"], m["aired_to"], m["aired_to_year"]) for m in response.json()["media"]} == {
        ("2026-07-03", "2026-09-21", None), (None, None, 2027),
    }


async def test_anime_recommendation_is_the_users_own(
    client, user_auth_headers, restricted_user_auth_headers, anime_for_detail, monkeypatch,
):
    """A guest has no ranking, so 403. The ranking itself is stubbed: `recommender_service`'s tests
    cover what it says, here an anime off the map."""
    async def fresh(*args, **kwargs):
        pass
    monkeypatch.setattr(recommender_service, "ensure_fresh", fresh)
    url = f"/media/anime/recommendation?anime_uuid={anime_for_detail['anime'].uuid}"
    assert (await client.get(url, headers=restricted_user_auth_headers)).status_code == 403
    resp = await client.get(url, headers=user_auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"recommendation": None, "not_ranked": "off_map"}
    missing = await client.get(f"/media/anime/recommendation?anime_uuid={uuid.uuid4()}", headers=user_auth_headers)
    assert missing.status_code == 404
