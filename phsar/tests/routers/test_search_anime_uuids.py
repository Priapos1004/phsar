"""The galaxy map's reads of the anime search, both through its own filter phase so they keep
what the search would list: GET /search/anime/uuids, every anime the filters keep, uncapped
and unordered; GET /search/anime/ranks, each one's "Top N%" by a sort."""

import pytest

from app.models.anime import Anime
from app.models.media import Media
from app.models.media_studio import MediaStudio
from app.models.studio import Studio
from tests._helpers import media_kwargs

_URL = "/search/anime/uuids"
_RANKS = "/search/anime/ranks"
_STUDIO = "Uu Studio Kept"


async def _studio_anime(db_session, mal_id: int, rows: list[tuple[str, Studio, float | None, int]]) -> dict[str, Anime]:
    """An anime per `(title, studio, score, votes)`, each one main media by its studio, from
    `mal_id` down."""
    anime = {}
    for i, (title, studio, score, votes) in enumerate(rows):
        a = Anime(mal_id=mal_id - i, title=title)
        db_session.add(a)
        await db_session.flush()
        media = Media(**media_kwargs(a.id, mal_id - i, title=title, score=score, scored_by=votes))
        db_session.add(media)
        await db_session.flush()
        db_session.add(MediaStudio(media_id=media.id, studio_id=studio.id))
        anime[title] = a
    await db_session.flush()
    return anime


@pytest.fixture
async def studio_anime(db_session) -> dict[str, Anime]:
    """Two anime by the test's studio, one by another; nothing else carries either name."""
    kept, other = Studio(name=_STUDIO), Studio(name="Uu Studio Other")
    db_session.add_all([kept, other])
    rows = [("Uu One", kept, 7.0, 1000), ("Uu Two", kept, 7.0, 1000), ("Uu Three", other, 7.0, 1000)]
    return await _studio_anime(db_session, -95200, rows)


async def test_lists_what_the_search_keeps(client, user_auth_headers, studio_anime):
    res = await client.get(_URL, params={"studio_name": _STUDIO}, headers=user_auth_headers)
    assert res.status_code == 200, res.text
    kept = {str(studio_anime[t].uuid) for t in ("Uu One", "Uu Two")}
    assert set(res.json()) == kept
    listed = await client.get("/search/anime", params={"studio_name": _STUDIO, "limit": 1000}, headers=user_auth_headers)
    assert {row["uuid"] for row in listed.json()} == kept


async def test_personal_filters_narrow_by_the_callers_ratings(client, user_auth_headers, studio_anime):
    # The caller has rated none of the fixture's anime.
    unrated = await client.get(_URL, params={"studio_name": _STUDIO, "rated": "none"}, headers=user_auth_headers)
    assert len(unrated.json()) == 2
    done = await client.get(_URL, params={"studio_name": _STUDIO, "rated": "all"}, headers=user_auth_headers)
    assert done.json() == []


async def test_a_guest_gets_the_catalogue_but_not_their_ratings(client, restricted_user_auth_headers, studio_anime):
    assert (await client.get(_URL, params={"studio_name": _STUDIO}, headers=restricted_user_auth_headers)).status_code == 200
    assert (await client.get(_URL, params={"rated": "none"}, headers=restricted_user_auth_headers)).status_code == 403
    assert (await client.get(_RANKS, params={"sort": "for_you"}, headers=restricted_user_auth_headers)).status_code == 403


async def test_ranks_share_ties_and_leave_out_what_has_no_value(client, user_auth_headers, db_session):
    """Popularity by the badge's rule: most votes Top 34% of three, the two tied on votes both
    Top 67% rather than one of them last, and the unscored anime left out, its votes counting
    only beside a score — where the filters alone keep all four."""
    studio = Studio(name="Uu Studio Ranked")
    db_session.add(studio)
    rows = [("Uu Few", 7.0, 500), ("Uu Few Too", 6.0, 500), ("Uu Many", 7.0, 2000), ("Uu Unscored", None, 0)]
    made = await _studio_anime(db_session, -95210, [(title, studio, score, votes) for title, score, votes in rows])
    anime = {title: str(a.uuid) for title, a in made.items()}
    params = {"studio_name": "Uu Studio Ranked"}
    ranked = await client.get(_RANKS, params={**params, "sort": "popularity"}, headers=user_auth_headers)
    assert ranked.status_code == 200, ranked.text
    assert ranked.json() == {anime["Uu Many"]: 34, anime["Uu Few"]: 67, anime["Uu Few Too"]: 67}
    assert set((await client.get(_URL, params=params, headers=user_auth_headers)).json()) == set(anime.values())


@pytest.mark.parametrize("url", [_URL, _RANKS])
@pytest.mark.parametrize(("param", "value"), [("top_percent", 0), ("top_percent", 101), ("genres", "Action")])
async def test_out_of_range_is_rejected(client, user_auth_headers, url, param, value):
    assert (await client.get(url, params={param: value}, headers=user_auth_headers)).status_code == 422
