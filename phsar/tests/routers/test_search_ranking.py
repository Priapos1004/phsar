"""Search ranking — title, description and notes — and sorting.

A title query keeps the rows where some title variant — the anime's own or any of
its media's — contains the query or fuzzy-matches it, substring hits first. No
title fixture carries a search embedding: a title search that still finds them
proves the title path joins none.

A description query ranks the media whose titles or description hold every query
word first, then semantic neighbours down to a cutoff set against the whole
catalogue, and retries with typo-tolerant words only when nothing matched. Its fixtures carry real
embeddings, and each test first asserts the distances it relies on, so a model or
catalogue change fails there instead of silently voiding the test.

A notes query runs the description tiers over the caller's own notes, and the anime
grain matches on its nearest note.

A sort orders the rows a query matched, or the whole catalogue without one.

The caller's own ratings and watchlist filter and sort it too. Their fixtures rate and
list through the real endpoints, as the caller and, where another user's rating must
not count, as the admin.

Every query goes through `_fixture_rows`, which scopes it to the fixture.
"""

import hashlib
import re
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import literal, select, update

from app.core.config import settings
from app.daos import search_filters
from app.daos.anime_dao import AnimeDAO
from app.daos.media_dao import MediaDAO
from app.daos.rating_dao import RatingDAO, _note_distance, note_cutoff
from app.daos.search_filters import (
    _escape_like,
    description_cutoff,
    weighted_mean_score_expr,
    weighted_mean_votes_expr,
    weighted_score_expr,
)
from app.daos.user_dao import UserDAO
from app.models.anime import Anime
from app.models.galaxy import GalaxyFit, GalaxyGroup
from app.models.genre import Genre, GenreType
from app.models.media import (
    AIRING_STATUS_CURRENTLY_AIRING,
    AIRING_STATUS_NOT_YET_AIRED,
    Media,
    MediaType,
    RelationType,
    SeasonType,
)
from app.models.media_genre import MediaGenre
from app.models.media_search import MediaSearch
from app.models.media_studio import MediaStudio
from app.models.rating_search import RatingSearch
from app.models.ratings import Ratings
from app.models.recommendation import HotReason, Recommendation, RecommendationVerdict
from app.models.studio import Studio
from app.models.tag import Tag
from app.models.user_settings import NameLanguage
from app.routers.search import MAX_SEARCH_LIMIT
from app.schemas.media_filter_schema import (
    ASCENDING_SORTS,
    MAX_GENRE_GROUPS,
    UNDIRECTED_SORTS,
    SortKey,
    SortValueFields,
)
from app.seeders.browse_seeder import CAROUSELS, CONTINUATIONS
from app.services import anime_search_service, media_search_service, recommender_service
from app.services.filter_service import sort_values
from app.services.media_search_service import media_title_texts
from app.services.vector_embedding_service import (
    create_media_embedding,
    generate_query_embedding,
)
from tests._helpers import (
    OUT_OF_BOUNDS_FILTERS,
    SentinelSeason,
    genres_param,
    list_media,
    media_kwargs,
    rate_media,
)

ANIME_SEARCH_URL = "/search/anime"
MEDIA_SEARCH_URL = "/search/media"

_RANK_SEASON = SentinelSeason(1902)

_BOTH_VIEWS = pytest.mark.parametrize("url", [ANIME_SEARCH_URL, MEDIA_SEARCH_URL], ids=["anime", "media"])


async def _make_anime(
    db_session, *, mal_id: int, title: str, media: list[dict] | None = None,
    in_season: bool = True, **columns,
) -> Anime:
    """An anime and its media, stamped with the sentinel season unless `in_season` is
    off or the media's overrides carry a season of their own. `media` holds each media's
    `media_kwargs` overrides; by default one Main media carrying the anime's own title,
    so the fixture serves the media view unchanged. `columns` are the anime's own beyond
    its title."""
    anime = Anime(mal_id=mal_id, title=title, **columns)
    db_session.add(anime)
    await db_session.flush()
    season = _RANK_SEASON.columns if in_season else {}
    for i, overrides in enumerate(media or [{"title": title}]):
        db_session.add(Media(**media_kwargs(anime.id, mal_id * 10 + i, **{**season, **overrides})))
    await db_session.flush()
    return anime


async def _fixture_rows(
    client, headers, *, url: str, expect: set[str], in_season: bool = True, **params,
) -> list[dict]:
    """The fixture's rows in response order, checked to be exactly `expect`.

    Order assertions pass on an empty or truncated list, so the check
    that makes them mean anything belongs here rather than in each test that
    remembers to write it. `expect` is the subset of the fixture the query must
    match: equality catches a match lost and a non-match let through alike, and
    a season string that stopped parsing — which is logged and dropped, silently
    widening the response to the catalogue.

    `in_season=False` drops the season scope, for rows that carry no season; the
    caller's title query scopes them instead."""
    if in_season:
        params["anime_season"] = _RANK_SEASON.filter
    resp = await client.get(url, params=params, headers=headers)
    assert resp.status_code == 200, resp.text
    titles = [a["title"] for a in resp.json()]
    assert set(titles) == expect, (
        f"response is not the expected match set: missing {sorted(expect - set(titles))}, "
        f"unexpected {sorted(set(titles) - expect)}"
    )
    return resp.json()


async def _ordered_fixture_titles(client, headers, **kwargs) -> list[str]:
    return [row["title"] for row in await _fixture_rows(client, headers, **kwargs)]


# ---------------------------------------------------------------------------
# Substring hits first, fuzzy hits after, non-matches out
# ---------------------------------------------------------------------------

_SUBSTRING_HIT = "Overlord of Darkness"
_FUZZY_HIT = "Lord, of Ashes"
_NON_MATCH = "Unrelated Anime"


@pytest.fixture
async def lord_of_set(db_session):
    """The anime against the query "lord of":

    - "Overlord of Darkness" contains it ("over·lord of"), the substring tier;
    - "Lord, of Ashes" matches only fuzzily — the comma breaks the substring, while
      every trigram of the query is still present (word_similarity 1.0);
    - "Unrelated Anime" matches neither.

    Everything else points the other way: by weighted score the fuzzy hit leads the
    substring hit, and the non-match would lead both."""
    rows = [
        (_SUBSTRING_HIT, 5.0, 10),
        (_FUZZY_HIT, 9.0, 100_000),
        (_NON_MATCH, 9.5, 1_000_000),
    ]
    for offset, (title, score, votes) in enumerate(rows):
        await _make_anime(
            db_session, mal_id=87001 + offset, title=title,
            media=[{"title": title, "score": score, "scored_by": votes}],
        )


@_BOTH_VIEWS
async def test_title_search_keeps_matches_substring_hits_first(
    client, user_auth_headers, lord_of_set, url,
):
    ordered = await _ordered_fixture_titles(
        client, user_auth_headers, url=url,
        expect={_SUBSTRING_HIT, _FUZZY_HIT}, query="lord of",
    )
    assert ordered == [_SUBSTRING_HIT, _FUZZY_HIT]


@_BOTH_VIEWS
async def test_title_search_sorts_the_rows_it_matched(client, user_auth_headers, lord_of_set, url):
    """By score the fuzzy hit (9.0) leads the substring hit (5.0), and the non-match
    stays out although it scores highest."""
    ordered = await _ordered_fixture_titles(
        client, user_auth_headers, url=url,
        expect={_SUBSTRING_HIT, _FUZZY_HIT}, query="lord of", sort="score",
    )
    assert ordered == [_FUZZY_HIT, _SUBSTRING_HIT]


@_BOTH_VIEWS
@pytest.mark.parametrize("query", ["LORD OF", "  lord of  "], ids=["upper", "padded"])
async def test_title_search_ignores_case_and_padding(
    client, user_auth_headers, lord_of_set, url, query,
):
    """Both variants would demote the substring hit if they reached the SQL as
    typed: a case-sensitive match misses "LORD OF", and the padded pattern
    `%  lord of  %` is contained in no title. The fuzzy tier ignores both, so the
    fuzzy hit would then lead."""
    ordered = await _ordered_fixture_titles(
        client, user_auth_headers, url=url,
        expect={_SUBSTRING_HIT, _FUZZY_HIT}, query=query,
    )
    assert ordered == [_SUBSTRING_HIT, _FUZZY_HIT]


@_BOTH_VIEWS
async def test_query_cap_counts_the_stripped_query(client, user_auth_headers, url):
    """A query over the cap only by its padding is accepted: the cap (see
    `test_out_of_range_is_rejected`) measures what reaches the SQL."""
    resp = await client.get(url, params={"query": f"  {'x' * 200}  "}, headers=user_auth_headers)
    assert resp.status_code == 200, resp.text


# ---------------------------------------------------------------------------
# The looser threshold runs only when the strict one matches nothing
# ---------------------------------------------------------------------------

_MID_WORD_TYPO_HIT = "Frieren Fixture"


@_BOTH_VIEWS
async def test_title_search_falls_back_when_nothing_clears_the_threshold(
    client, user_auth_headers, db_session, url,
):
    """"friren" drops a letter mid-word, so the stretch of "frieren" it matches
    shares 5 of 10 trigrams with it — 0.5, under the first threshold. Nothing
    matches at that one, so the search retries at the fallback and finds it."""
    await _make_anime(db_session, mal_id=87301, title=_MID_WORD_TYPO_HIT)
    await _ordered_fixture_titles(
        client, user_auth_headers, url=url, expect={_MID_WORD_TYPO_HIT}, query="friren",
    )


@_BOTH_VIEWS
async def test_title_search_skips_the_fallback_when_something_matches(
    client, user_auth_headers, db_session, url,
):
    await _make_anime(db_session, mal_id=87301, title=_MID_WORD_TYPO_HIT)
    await _make_anime(db_session, mal_id=87302, title="Friren Academy")
    await _ordered_fixture_titles(
        client, user_auth_headers, url=url, expect={"Friren Academy"}, query="friren",
    )


# ---------------------------------------------------------------------------
# A media's titles reach its anime, without rescoping the anime's aggregates
# ---------------------------------------------------------------------------

async def test_media_title_reaches_its_anime(client, user_auth_headers, db_session):
    """A side story's own title finds its anime, and the anime still scores over
    its main story.

    The match is decided in HAVING over all the anime's media. Deciding it in
    WHERE would narrow the grouped rows to the side story, whose relation weight is
    0, leaving avg_score NULL — so `score_min` would drop the anime."""
    await _make_anime(db_session, mal_id=87101, title="Hagane Alchemist", media=[
        {"title": "Hagane Alchemist", "score": 8.0, "scored_by": 1000},
        {
            "title": "Fullmetal Alchemist: Brotherhood",
            "relation_type": RelationType.SideStory, "score": 6.0, "scored_by": 1000,
        },
    ])
    await _ordered_fixture_titles(
        client, user_auth_headers, url=ANIME_SEARCH_URL,
        expect={"Hagane Alchemist"}, query="brotherhood", score_min=7,
    )


async def test_synonym_reaches_its_anime(client, user_auth_headers, db_session):
    """Synonyms (`other_names`, a JSONB list) are a title variant too. Placed on a
    side story, so the same WHERE-instead-of-HAVING regression fails here as well."""
    await _make_anime(db_session, mal_id=87201, title="Shingeki Fixture", media=[
        {"title": "Shingeki Fixture", "score": 8.0, "scored_by": 1000},
        {
            "title": "Shingeki Fixture OVA", "other_names": ["Attack on Titan OVA"],
            "relation_type": RelationType.SideStory,
        },
    ])
    await _ordered_fixture_titles(
        client, user_auth_headers, url=ANIME_SEARCH_URL,
        expect={"Shingeki Fixture"}, query="attack on titan", score_min=7,
    )


# ---------------------------------------------------------------------------
# Description search: literal hits first, semantic ones down to the cutoff,
# a typo-tolerant retry only when nothing matched
# ---------------------------------------------------------------------------

_LITERAL = "Fixture Garden"
_LITERAL_UNEMBEDDED = "Fixture Letters"
_CLOSE = "Izume"
_HUB = "Izumo Shrine"
_INFIX = "Fixture Tankery"
_LEAP = "Fixture Summer"
# Enough far rows that on the suite's own empty database, where the fixtures are the whole population
# `description_cutoff` averages, the mean sits high enough for every premise below; a prod
# restore holds them too.
_FAR = ("Fixture Kitchen", "Fixture Ledger", "Fixture Circuit")
_TITLE_HIT = "Fixture Court"

# title → (its media's column overrides, whether it gets an embedding); one
# single-media anime each.
_DESCRIBED = {
    _LITERAL: ({
        "description": "Izumi tends a quiet garden behind the old shrine and trades seeds with the "
        "neighbours over the fence every spring.",
        "score": 6.0,
    }, True),
    _LITERAL_UNEMBEDDED: ({"description": "Izumi writes letters to a pen pal she has never met.", "score": 7.0}, False),
    _CLOSE: ({"description": "Izume.", "score": 8.0}, True),
    _HUB: ({"description": "", "score": 9.5}, True),
    _INFIX: ({"description": "Miho Nishizumi commands a tank crew at a girls' academy.", "score": 9.5}, True),
    _LEAP: ({
        "description": "A schoolgirl discovers she can leap back into the past and relive the same "
        "summer day again and again.",
    }, True),
    _FAR[0]: ({
        "description": "Rival chefs compete in a seaside restaurant's annual cooking contest, judged by the town mayor.",
        "score": 9.5,
    }, True),
    _FAR[1]: ({
        "description": "An accountant audits quarterly tax filings for a mid-sized logistics company.",
        "score": 9.5,
    }, True),
    _FAR[2]: ({
        "description": "Engineers race solar-powered cars across the desert for a university prize.",
        "score": 9.5,
    }, True),
    _TITLE_HIT: ({
        "name_eng": "Though I Am an Inept Villainess",
        "description": "Two consorts-in-training swap bodies on the night of a comet.",
    }, False),
}


async def _describe(db_session, *titles: str) -> None:
    """One single-media anime per title, in the order given (so in id order), its
    embedding written by the save path's own encoder."""
    for title in titles:
        overrides, embedded = _DESCRIBED[title]
        anime = await _make_anime(
            db_session, mal_id=87401 + list(_DESCRIBED).index(title), title=title,
            media=[{"title": title, **overrides}],
        )
        media = (await db_session.execute(select(Media).where(Media.anime_id == anime.id))).scalar_one()
        if embedded:
            await create_media_embedding(db_session, media.id, media_title_texts(media), media.description)


async def _distances_and_cutoff(db_session, query: str) -> tuple[dict[str, float], float]:
    """Each embedded fixture media's raw description distance to `query` — the empty
    description included, which the search itself never measures — and the cutoff
    the search applies."""
    query_embedding = await generate_query_embedding(query)
    rows = await db_session.execute(
        select(Media.title, MediaSearch.description_embedding.cosine_distance(query_embedding))
        .join(MediaSearch, MediaSearch.media_id == Media.id)
        .where(Media.anime_season_year == _RANK_SEASON.year)
    )
    cutoff = (await db_session.execute(select(description_cutoff(query_embedding)))).scalar_one()
    return dict(rows.tuples().all()), cutoff


@_BOTH_VIEWS
async def test_description_name_query_ranks_literal_hits_first(
    client, user_auth_headers, db_session, url,
):
    """For "izumi" the vector prefers "Izume", which was also created first, yet the
    two descriptions naming Izumi lead: the embedded one, then the one without an
    embedding, which only an outer join keeps. "Izume" follows as a semantic hit under
    the cutoff.

    Two rows stay out that a looser rule would let in. "Izumo Shrine" has an empty
    description, though its title-only vector sits under the cutoff too. "Fixture
    Tankery" names Nishizumi, which contains the query, but no word of it starts with
    it."""
    await _describe(
        db_session,
        _CLOSE, _HUB, _INFIX, _LITERAL_UNEMBEDDED, _LITERAL, *_FAR,
    )
    dist, cutoff = await _distances_and_cutoff(db_session, "izumi")
    assert dist[_CLOSE] < dist[_LITERAL]
    assert max(dist[_CLOSE], dist[_HUB]) <= cutoff < min(dist[_INFIX], *(dist[t] for t in _FAR))

    ordered = await _ordered_fixture_titles(
        client, user_auth_headers, url=url, expect={_LITERAL, _LITERAL_UNEMBEDDED, _CLOSE},
        query="izumi", search_type="description",
    )
    assert ordered == [_LITERAL, _LITERAL_UNEMBEDDED, _CLOSE]


@_BOTH_VIEWS
async def test_description_search_sorts_the_rows_it_matched(
    client, user_auth_headers, db_session, url,
):
    """By score the three "izumi" hits come out in the reverse of their relevance
    order. The rows the query does not match all score higher, so a sort that
    reached past the match set would put them first."""
    await _describe(
        db_session,
        _CLOSE, _HUB, _INFIX, _LITERAL_UNEMBEDDED, _LITERAL, *_FAR,
    )
    ordered = await _ordered_fixture_titles(
        client, user_auth_headers, url=url, expect={_LITERAL, _LITERAL_UNEMBEDDED, _CLOSE},
        query="izumi", search_type="description", sort="score",
    )
    assert ordered == [_CLOSE, _LITERAL_UNEMBEDDED, _LITERAL]


@_BOTH_VIEWS
async def test_description_search_keeps_close_rows_and_cuts_far_ones(
    client, user_auth_headers, db_session, url,
):
    """No description holds every word of the query ("Fixture Tankery" has "girls'"
    and nothing else), so every row here is semantic: "Fixture Summer" sits under the
    cutoff and stays, the rest sit above it and go."""
    await _describe(db_session, _LEAP, _INFIX, *_FAR)
    query = "a girl who travels back in time"
    dist, cutoff = await _distances_and_cutoff(db_session, query)
    assert dist[_LEAP] <= cutoff < min(dist[_INFIX], *(dist[t] for t in _FAR))

    await _ordered_fixture_titles(
        client, user_auth_headers, url=url, expect={_LEAP}, query=query, search_type="description",
    )


@_BOTH_VIEWS
async def test_description_search_retries_typos_only_when_nothing_matched(
    client, user_auth_headers, db_session, url,
):
    """"izumy" starts no word and sits beyond the cutoff from every vector here, so the
    strict pass is empty and the typo-tolerant retry finds the two descriptions naming
    Izumi. Nishizumi stays under its threshold."""
    await _describe(
        db_session, _INFIX, _LITERAL_UNEMBEDDED, _LITERAL, *_FAR,
    )
    dist, cutoff = await _distances_and_cutoff(db_session, "izumy")
    assert min(dist.values()) > cutoff

    ordered = await _ordered_fixture_titles(
        client, user_auth_headers, url=url, expect={_LITERAL, _LITERAL_UNEMBEDDED},
        query="izumy", search_type="description",
    )
    assert ordered == [_LITERAL, _LITERAL_UNEMBEDDED]


@_BOTH_VIEWS
async def test_description_literal_tier_reads_titles_too(
    client, user_auth_headers, db_session, url,
):
    """"villainess" appears only in the English title, never in the synopsis — the
    shape of "Though I Am an Inept Villainess". Without an embedding the row
    can only surface through the literal tier, so a tier reading the description
    alone returns nothing."""
    await _describe(db_session, _TITLE_HIT, *_FAR)
    await _ordered_fixture_titles(
        client, user_auth_headers, url=url, expect={_TITLE_HIT}, query="villainess", search_type="description",
    )


async def test_description_literal_hit_on_a_side_story_reaches_its_anime(
    client, user_auth_headers, db_session,
):
    """Only the side story's description names Izumi. The match is decided in HAVING
    over all the anime's media; deciding it in WHERE would narrow the grouped rows to
    the side story, whose relation weight is 0, leaving avg_score NULL — so
    `score_min` would drop the anime."""
    await _make_anime(db_session, mal_id=87501, title="Hagane Garden", media=[
        {
            "title": "Hagane Garden", "description": "A gardener restores an abandoned greenhouse.",
            "score": 8.0, "scored_by": 1000,
        },
        {
            "title": "Hagane Garden Special", "description": "Izumi visits the greenhouse.",
            "relation_type": RelationType.SideStory, "score": 6.0, "scored_by": 1000,
        },
    ])
    await _ordered_fixture_titles(
        client, user_auth_headers, url=ANIME_SEARCH_URL, expect={"Hagane Garden"},
        query="izumi", search_type="description", score_min=7,
    )


# ---------------------------------------------------------------------------
# Notes search: the description tiers over the caller's own notes, the anime grain
# on its nearest note, the matched note quoted on the card
# ---------------------------------------------------------------------------

_NOTE_LITERAL = "Izumi's speech at the end got me."
_NOTE_NEAR = "Izume."
_NOTE_QUOTED = "Izumi was the best part, her speech at the end got me."

# Anime → its media (title, the caller's note); the admin notes "Nt Theirs" instead.
_NOTED = {
    "Nt Literal": [("Nt Literal", _NOTE_LITERAL)],
    "Nt Near": [("Nt Near", _NOTE_NEAR)],
    "Nt Far": [("Nt Far", "The tax audit subplot dragged on forever.")],
    "Nt Far Too": [("Nt Far Too", "Mecha battles were loud and the pilots kept screaming.")],
    "Nt Pair": [("Nt Pair", _NOTE_NEAR), ("Nt Pair 2", "The villain's backstory reveal in the finale felt rushed.")],
    "Nt Quote": [("Nt Quote", _NOTE_NEAR), ("Nt Quote 2", _NOTE_QUOTED)],
    "Nt Theirs": [("Nt Theirs", None)],
}


@pytest.fixture
async def noted_set(db_session, client, user_auth_headers, admin_auth_headers):
    await _make_franchises(
        db_session, {anime: [(title, {}) for title, _ in media] for anime, media in _NOTED.items()}, mal_id=87861,
    )
    notes = {title: note for media in _NOTED.values() for title, note in media}
    uuids = await _media_uuids(db_session, notes)
    for title, note in notes.items():
        if note:
            await rate_media(client, user_auth_headers, uuids[title], _DONE, note=note)
    await rate_media(client, admin_auth_headers, uuids["Nt Theirs"], _DONE, note="Izumi again.")


async def _note_caller(db_session) -> int:
    """The user whose notes `noted_set` wrote."""
    return (await db_session.execute(
        select(Ratings.user_id).join(Media, Media.id == Ratings.media_id).where(Media.title == "Nt Near")
    )).scalar_one()


async def _note_distances_and_cutoff(db_session, query: str) -> tuple[dict[str, float], float]:
    """Each of the caller's fixture notes' distance to `query`, by media title, and the
    cutoff the search applies."""
    query_embedding = await generate_query_embedding(query)
    caller = await _note_caller(db_session)
    rows = await db_session.execute(
        select(Media.title, _note_distance(query_embedding))
        .join(Ratings, Ratings.media_id == Media.id)
        .join(RatingSearch, RatingSearch.rating_id == Ratings.id)
        .where(Ratings.user_id == caller, Media.anime_season_year == _RANK_SEASON.year)
    )
    cutoff = (await db_session.execute(select(note_cutoff(query_embedding, caller)))).scalar_one()
    return dict(rows.tuples().all()), cutoff


@pytest.mark.parametrize(("url", "literal", "semantic"), [
    (ANIME_SEARCH_URL, {"Nt Literal", "Nt Quote"}, {"Nt Near", "Nt Pair"}),
    (MEDIA_SEARCH_URL, {"Nt Literal", "Nt Quote 2"}, {"Nt Near", "Nt Pair", "Nt Quote"}),
], ids=["anime", "media"])
async def test_notes_search_ranks_literal_hits_first(
    client, user_auth_headers, db_session, noted_set, url, literal, semantic,
):
    """For "izumi" the vector prefers `_NOTE_NEAR`, yet the notes naming Izumi
    lead; the near notes follow under the cutoff and the far ones go. The admin's note
    names Izumi too, but it is not the caller's."""
    dist, cutoff = await _note_distances_and_cutoff(db_session, "izumi")
    assert dist["Nt Near"] < dist["Nt Literal"]
    assert dist["Nt Near"] <= cutoff < min(dist["Nt Far"], dist["Nt Far Too"], dist["Nt Pair 2"])

    ordered = await _ordered_fixture_titles(
        client, user_auth_headers, url=url, expect=literal | semantic, query="izumi", search_type="rating_notes",
    )
    assert set(ordered[:len(literal)]) == literal


async def test_notes_anime_grain_matches_on_its_nearest_note(client, user_auth_headers, db_session, noted_set):
    """"Nt Pair" has one near note and one far one: it matches on the near note, as its
    media does at the media grain, where averaging the two would cut it."""
    dist, cutoff = await _note_distances_and_cutoff(db_session, "izumi")
    assert dist["Nt Pair"] <= cutoff < (dist["Nt Pair"] + dist["Nt Pair 2"]) / 2

    resp = await client.get(
        ANIME_SEARCH_URL, params={"query": "izumi", "search_type": "rating_notes", "anime_season": _RANK_SEASON.filter},
        headers=user_auth_headers,
    )
    assert resp.status_code == 200, resp.text
    assert "Nt Pair" in {a["title"] for a in resp.json()}


@pytest.mark.parametrize(("url", "quoted"), [
    (ANIME_SEARCH_URL, {"Nt Literal": _NOTE_LITERAL, "Nt Near": _NOTE_NEAR, "Nt Pair": _NOTE_NEAR, "Nt Quote": _NOTE_QUOTED}),
    (MEDIA_SEARCH_URL, {
        "Nt Literal": _NOTE_LITERAL, "Nt Near": _NOTE_NEAR, "Nt Pair": _NOTE_NEAR,
        "Nt Quote": _NOTE_NEAR, "Nt Quote 2": _NOTE_QUOTED,
    }),
], ids=["anime", "media"])
async def test_notes_search_quotes_the_matched_note(client, user_auth_headers, db_session, noted_set, url, quoted):
    """An anime quotes its literal note over a nearer semantic one, as it ranked; a media
    its own note. A title search quotes nothing."""
    dist, _ = await _note_distances_and_cutoff(db_session, "izumi")
    assert dist["Nt Quote"] < dist["Nt Quote 2"]

    params = {"query": "izumi", "search_type": "rating_notes", "anime_season": _RANK_SEASON.filter}
    resp = await client.get(url, params=params, headers=user_auth_headers)
    assert resp.status_code == 200, resp.text
    assert {r["title"]: r["matched_note"] for r in resp.json()} == quoted

    resp = await client.get(url, params={**params, "query": "nt", "search_type": "title"}, headers=user_auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() and all(r["matched_note"] is None for r in resp.json())


async def test_query_without_a_word_still_runs(client, user_auth_headers, db_session, noted_set):
    """A query with no word in it has no literal tier, and the queries that order by
    that tier's stand-in still run (`literal_matches` says why they might not): the
    media grain's passes, and the anime grain's note quote."""
    for search_type in ("description", "rating_notes"):
        resp = await client.get(
            MEDIA_SEARCH_URL, params={"query": "😭!!", "search_type": search_type}, headers=user_auth_headers,
        )
        assert resp.status_code == 200, resp.text

    anime_id = (await _ids(db_session, Anime, ["Nt Near"]))["Nt Near"]
    best = await RatingDAO().best_note_by_anime_id(db_session, await _note_caller(db_session), "😭!!", [anime_id])
    assert best == {anime_id: _NOTE_NEAR}


# ---------------------------------------------------------------------------
# Sorting
# ---------------------------------------------------------------------------

async def _make_single(
    db_session, *, mal_id: int, title: str, score: float | None = None, scored_by: int = 0, **columns,
) -> None:
    """An anime and its one Main media, both carrying `title` and `columns`, so one
    expected order serves both grains."""
    await _make_anime(
        db_session, mal_id=mal_id, title=title,
        media=[{"title": title, "score": score, "scored_by": scored_by, **columns}], **columns,
    )


_FEW_VOTES, _BALANCED, _CROWD, _UNSCORED = "Sort Few Votes", "Sort Balanced", "Sort Crowd", "Sort Unscored"
_SCORE_TITLES = {_FEW_VOTES, _BALANCED, _CROWD, _UNSCORED}


@pytest.fixture
async def score_set(db_session):
    """Weighted scores: Balanced 40.0, Crowd 37.8, Few Votes 18.0, Unscored none.
    Inserted so that neither id order matches any sort."""
    rows = [
        (_CROWD, 6.0, 2_000_000),
        (_FEW_VOTES, 9.0, 100),
        (_UNSCORED, None, 0),
        (_BALANCED, 8.0, 100_000),
    ]
    for offset, (title, score, votes) in enumerate(rows):
        await _make_single(db_session, mal_id=87601 + offset, title=title, score=score, scored_by=votes)


@_BOTH_VIEWS
@pytest.mark.parametrize(("params", "expected"), [
    ({}, [_BALANCED, _CROWD, _FEW_VOTES, _UNSCORED]),
    ({"sort": "relevance"}, [_BALANCED, _CROWD, _FEW_VOTES, _UNSCORED]),
    ({"sort": "relevance", "sort_dir": "asc"}, [_BALANCED, _CROWD, _FEW_VOTES, _UNSCORED]),
    ({"sort": "top_rated"}, [_BALANCED, _CROWD, _FEW_VOTES, _UNSCORED]),
    ({"sort": "score"}, [_FEW_VOTES, _BALANCED, _CROWD, _UNSCORED]),
    ({"sort": "score", "sort_dir": "asc"}, [_CROWD, _BALANCED, _FEW_VOTES, _UNSCORED]),
    ({"sort": "popularity"}, [_CROWD, _BALANCED, _FEW_VOTES, _UNSCORED]),
], ids=["default", "relevance", "relevance_asc", "top_rated", "score", "score_asc", "popularity"])
async def test_score_sorts_disagree_and_keep_the_unscored_last(
    client, user_auth_headers, score_set, url, params, expected,
):
    """Without a query, relevance is top rated, and ignores a direction. An unscored
    row goes last in either direction."""
    ordered = await _ordered_fixture_titles(
        client, user_auth_headers, url=url, expect=set(expected), **params,
    )
    assert ordered == expected


@_BOTH_VIEWS
async def test_limit_cuts_the_sorted_list(client, user_auth_headers, score_set, url):
    ordered = await _ordered_fixture_titles(
        client, user_auth_headers, url=url, expect={_FEW_VOTES, _BALANCED}, sort="score", limit=2,
    )
    assert ordered == [_FEW_VOTES, _BALANCED]


@_BOTH_VIEWS
@pytest.mark.parametrize(("param", "value"), [
    ("limit", 0), ("limit", 1001), ("query", "x" * 201),
    ("genres", "Action"), ("genres", genres_param()), ("genres", genres_param(*[{"include": ["Action"]}] * 4)),
    ("genres", genres_param({})), ("genres", genres_param({"include": [f"G{n}" for n in range(6)]})),
    ("genres", genres_param({"include": ["Action"], "not": ["Drama"]})),
    ("genres", genres_param({"include": ["a\0b"]})), ("query", "a\0b"), ("studio_name", ["Bones"] * 101),
    *OUT_OF_BOUNDS_FILTERS,
], ids=lambda value: ascii(value)[:40])
async def test_out_of_range_is_rejected(client, user_auth_headers, url, param, value):
    resp = await client.get(url, params={param: value}, headers=user_auth_headers)
    assert resp.status_code == 422


# (title, name_eng, name_jap). Latin "Japanese" names, so the order never depends on
# how the collation ranks kana against Latin. Mirrored by the frontend's `resolveTitle`
# test in format-string.test.ts.
_NAMED = {
    "Delta": ("Alpha", "Kilo"),
    "Charlie": (None, "Hotel"),
    "Bravo": ("", None),
    "Echo": ("Able", ""),
}


@_BOTH_VIEWS
@pytest.mark.parametrize(("language", "params", "expected"), [
    ("english", {"sort": "title"}, ["Echo", "Delta", "Bravo", "Charlie"]),
    ("english", {"sort": "title", "sort_dir": "desc"}, ["Charlie", "Bravo", "Delta", "Echo"]),
    ("japanese", {"sort": "title"}, ["Bravo", "Echo", "Charlie", "Delta"]),
    ("romaji", {"sort": "title"}, ["Bravo", "Charlie", "Delta", "Echo"]),
], ids=["english", "english_desc", "japanese", "romaji"])
async def test_title_sort_follows_the_name_language(
    client, user_auth_headers, db_session, url, language, params, expected,
):
    """English sorts Able, Alpha, then the two rows whose English name is missing or
    empty under their romaji titles. Japanese falls back to romaji, not English: Echo's
    empty Japanese name puts it at "Echo", where English would put it first. Weighted
    scores rank Delta, Charlie, Bravo, Echo — none of the expected orders."""
    for offset, (title, (name_eng, name_jap)) in enumerate(_NAMED.items()):
        await _make_single(
            db_session, mal_id=87611 + offset, title=title, score=9.0 - offset, scored_by=1000,
            name_eng=name_eng, name_jap=name_jap,
        )
    resp = await client.put("/users/settings", json={"name_language": language}, headers=user_auth_headers)
    assert resp.status_code == 200, resp.text

    ordered = await _ordered_fixture_titles(
        client, user_auth_headers, url=url, expect=set(_NAMED), **params,
    )
    assert ordered == expected


def _at(day: int) -> datetime:
    return datetime(2024, 1, day, tzinfo=UTC)


@_BOTH_VIEWS
@pytest.mark.parametrize(("params", "expected"), [
    ({"sort": "added"},
     ["Added 3", "Added 2", "Added 1", "Tied Better", "Tied Worse", "Tied D", "Tied C", "Tied B", "Tied A"]),
    ({"sort": "added", "sort_dir": "asc"},
     ["Tied A", "Tied B", "Tied C", "Tied D", "Tied Better", "Tied Worse", "Added 1", "Added 2", "Added 3"]),
], ids=["newest_first", "oldest_first"])
async def test_added_sort_breaks_ties_by_score_then_id(
    client, user_auth_headers, db_session, url, params, expected,
):
    """"Added 1-3" order by their timestamps against their weighted scores. "Tied
    Better" and "Tied Worse" share a timestamp and order by score, newest-first against
    their ids.
    "Tied A-D" share both, unscored, so only the id orders them, in the sort's
    direction: newest-first puts the last inserted first, against insertion order."""
    rows = [
        ("Added 1", _at(10), 9.0),
        ("Added 2", _at(11), 8.0),
        ("Added 3", _at(12), 7.0),
        ("Tied Better", _at(5), 8.0),
        ("Tied Worse", _at(5), 6.0),
        *((f"Tied {letter}", _at(1), None) for letter in "ABCD"),
    ]
    for offset, (title, created_at, score) in enumerate(rows):
        await _make_single(
            db_session, mal_id=87621 + offset, title=title, score=score, scored_by=1000, created_at=created_at,
        )
    ordered = await _ordered_fixture_titles(
        client, user_auth_headers, url=url, expect=set(expected), **params,
    )
    assert ordered == expected


_DAY_UUIDS = [UUID(int=n * 0x1000_0000_0000_0000_0000_0000_0001) for n in range(1, 7)]


def _daily_order(day: date) -> list[str]:
    """The fixture titles as the random sort should order them on `day`: md5 of the
    uuid and the date, descending."""
    return [
        f"Shuffled {uuid}"
        for uuid in sorted(_DAY_UUIDS, key=lambda u: hashlib.md5(f"{u}{day.isoformat()}".encode()).hexdigest(), reverse=True)
    ]


@_BOTH_VIEWS
async def test_random_sort_is_one_order_per_day(
    client, user_auth_headers, admin_auth_headers, db_session, monkeypatch, url,
):
    """Every viewer gets the same order on a day, whatever direction a link asks for, and
    another day gets another."""
    for offset, uuid in enumerate(_DAY_UUIDS):
        await _make_single(db_session, mal_id=87641 + offset, title=f"Shuffled {uuid}", uuid=uuid)
    first, second = date(2026, 1, 1), date(2026, 1, 2)
    assert _daily_order(first) != _daily_order(second)

    for day in (first, second):
        monkeypatch.setattr(search_filters, "utc_today", lambda day=day: day)
        for headers, direction in ((user_auth_headers, {}), (admin_auth_headers, {"sort_dir": "asc"})):
            ordered = await _ordered_fixture_titles(
                client, headers, url=url, expect=set(_daily_order(day)), sort="random", **direction,
            )
            assert ordered == _daily_order(day)


def _season(name: SeasonType | None, year: int) -> dict:
    return {"anime_season_name": name, "anime_season_year": year}


_UNAIRED = {"airing_status": AIRING_STATUS_NOT_YET_AIRED}
_SIDE = {"relation_type": RelationType.SideStory}
_MOVIE = {"media_type": MediaType.Movie}

# Anime → its media (title, columns), every title holding the token "Zqv" that scopes
# the query. Inserted in this order, which no sort matches.
_RELEASE_FIXTURE = {
    "Zqv Someday": [
        ("Zqv Someday", _season(SeasonType.Fall, 2018)),
        ("Zqv Someday 2", _UNAIRED),
    ],
    "Zqv Old": [("Zqv Old", _season(SeasonType.Spring, 2001))],
    "Zqv Undated": [("Zqv Undated", {})],
    "Zqv Sequel": [
        ("Zqv Sequel", _season(SeasonType.Fall, 2010)),
        ("Zqv Sequel 2", {**_season(SeasonType.Fall, 2030), **_UNAIRED}),
    ],
    "Zqv Newer": [
        ("Zqv Newer", _season(SeasonType.Fall, 2003)),
        ("Zqv Newer 2", _season(SeasonType.Winter, 2015)),
    ],
    "Zqv Announced": [
        ("Zqv Announced", _season(SeasonType.Summer, 2020)),
        ("Zqv Announced 3", {**_season(SeasonType.Spring, 2031), **_UNAIRED}),
        ("Zqv Announced 2", {**_season(SeasonType.Winter, 2030), **_UNAIRED}),
        ("Zqv Announced TBA", _UNAIRED),
    ],
    "Zqv Middle": [("Zqv Middle", _season(SeasonType.Summer, 2008))],
    "Zqv Recap": [
        ("Zqv Recap", _season(SeasonType.Spring, 2012)),
        ("Zqv Recap OVA", {**_season(SeasonType.Fall, 2025), **_SIDE}),
        ("Zqv Recap Movie", {**_season(SeasonType.Winter, 2029), **_UNAIRED, **_SIDE}),
        ("Zqv Recap Special", {**_UNAIRED, **_SIDE}),
    ],
    "Zqv Year": [
        ("Zqv Year", _season(SeasonType.Fall, 2011)),
        ("Zqv Year 2", {**_season(None, 2030), **_UNAIRED}),
    ],
}


async def _make_franchises(db_session, fixture: dict, *, mal_id: int, in_season: bool = True) -> None:
    """One anime per `fixture` key with its `(title, columns)` media, mal ids counting
    up from `mal_id`."""
    for offset, (title, media) in enumerate(fixture.items()):
        await _make_anime(
            db_session, mal_id=mal_id + offset, title=title, in_season=in_season,
            media=[{"title": media_title, **columns} for media_title, columns in media],
        )


@pytest.fixture
async def release_set(db_session):
    await _make_franchises(db_session, _RELEASE_FIXTURE, mal_id=87651, in_season=False)


# Old Spring 2001 · Middle Summer 2008 · Recap its main story, Spring 2012 (its side
# stories aired Fall 2025, are announced for Winter 2029 and announced undated) · Newer
# its latest aired, Winter 2015 (not Fall 2003) · Announced its next announced, Winter
# 2030 (not Spring 2031, and not its undated one or its aired Summer 2020) · Sequel Fall
# 2030 · Year 2030 without a season, after every season of it · Someday TBA, though it aired Fall 2018 · Undated nothing, last either way.
_ANIME_RELEASE_SEASONS = {
    "Zqv Old": "Spring 2001", "Zqv Middle": "Summer 2008", "Zqv Recap": "Spring 2012",
    "Zqv Newer": "Winter 2015", "Zqv Announced": "Winter 2030", "Zqv Sequel": "Fall 2030",
    "Zqv Year": "2030", "Zqv Someday": "TBA", "Zqv Undated": None,
}
_ANIME_RELEASE_ASC = list(_ANIME_RELEASE_SEASONS)


# Each media at its own season, side stories included; the undated announcements tie at
# TBA and, all unscored, follow their ids.
_MEDIA_RELEASE_ASC = [
    "Zqv Old", "Zqv Newer", "Zqv Middle", "Zqv Sequel", "Zqv Year", "Zqv Recap", "Zqv Newer 2", "Zqv Someday",
    "Zqv Announced", "Zqv Recap OVA", "Zqv Recap Movie", "Zqv Announced 2", "Zqv Sequel 2", "Zqv Year 2",
    "Zqv Announced 3", "Zqv Someday 2", "Zqv Announced TBA", "Zqv Recap Special", "Zqv Undated",
]


@pytest.mark.parametrize(("url", "ascending"), [
    (ANIME_SEARCH_URL, _ANIME_RELEASE_ASC),
    (MEDIA_SEARCH_URL, _MEDIA_RELEASE_ASC),
], ids=["anime", "media"])
@pytest.mark.parametrize("params", [
    {"sort": "release"},
    {"sort": "release", "sort_dir": "desc"},
], ids=["asc", "desc"])
async def test_release_sort_is_one_timeline(client, user_auth_headers, release_set, url, ascending, params):
    """Ascending by default; descending reverses every dated and TBA row, and the
    row without a season stays last."""
    expected = [*reversed(ascending[:-1]), ascending[-1]] if "sort_dir" in params else ascending
    ordered = await _ordered_fixture_titles(
        client, user_auth_headers, url=url, expect=set(expected), in_season=False, query="zqv", **params,
    )
    assert ordered == expected


_AIRING = {"airing_status": AIRING_STATUS_CURRENTLY_AIRING}
# Today, for every latest-aired test: the date an airing row sits at, and what an
# announcement's season is measured against.
_TODAY = date(2026, 12, 13)


def _ran(start: date, end: date | None = None) -> dict:
    return {"aired_from": start, "aired_to": end}


@pytest.fixture
def pinned_today(monkeypatch):
    monkeypatch.setattr(search_filters, "utc_today", lambda: _TODAY)


# Anime → its media, every title holding "Zqa"; `_ANIME_AIRED` says where each sits. Airing
# Only scores, so it leads its media's tie at today with Finished Airing 2, which doesn't.
_AIRED_FIXTURE = {
    "Zqa Finished Airing": [
        ("Zqa Finished Airing", {**_season(SeasonType.Spring, 2017), **_ran(date(2017, 4, 5), date(2017, 6, 20))}),
        ("Zqa Finished Airing 2", {**_season(SeasonType.Fall, 2026), **_AIRING, **_ran(date(2026, 10, 4))}),
    ],
    "Zqa Nothing": [("Zqa Nothing", {})],
    "Zqa Announced Only": [
        ("Zqa Announced Only 2", {**_season(SeasonType.Fall, 2027), **_UNAIRED}),
        ("Zqa Announced Only", {**_season(SeasonType.Winter, 2027), **_UNAIRED}),
    ],
    "Zqa Side Later": [
        ("Zqa Side Later", {**_season(SeasonType.Spring, 2019), **_ran(date(2019, 4, 6), date(2019, 6, 29))}),
        ("Zqa Side Later OVA", {**_season(SeasonType.Fall, 2025), **_SIDE, **_ran(date(2025, 10, 1), date(2025, 10, 1))}),
    ],
    "Zqa Undated Only": [("Zqa Undated Only", _UNAIRED)],
    "Zqa Finished Announced": [
        ("Zqa Finished Announced", {**_season(SeasonType.Fall, 2020), **_ran(date(2020, 10, 3), date(2020, 12, 19))}),
        ("Zqa Finished Announced 2", {**_season(SeasonType.Winter, 2030), **_UNAIRED}),
    ],
    "Zqa Airing Only": [
        ("Zqa Airing Only", {**_season(SeasonType.Fall, 2026), **_AIRING, **_ran(date(2026, 10, 2)), "score": 7.0, "scored_by": 1000}),
        ("Zqa Airing Only 2", {**_season(SeasonType.Spring, 2029), **_UNAIRED}),
    ],
    "Zqa Early Finish": [
        ("Zqa Early Finish", {
            **_season(SeasonType.Summer, 2026), **_ran(date(2026, 7, 5), date(2026, 9, 20)), "score": 9.0, "scored_by": 100_000,
        }),
    ],
    "Zqa Late Finish": [
        ("Zqa Late Finish", {
            **_season(SeasonType.Summer, 2026), **_ran(date(2026, 7, 2), date(2026, 12, 12)), "score": 6.0, "scored_by": 1000,
        }),
        ("Zqa Late Finish Side", {**_season(SeasonType.Summer, 2026), **_SIDE, **_AIRING, **_ran(date(2026, 7, 5), date(2026, 12, 20))}),
    ],
    "Zqa Movie": [
        ("Zqa Movie", {**_season(SeasonType.Summer, 2024), **_ran(date(2024, 8, 30)), **_MOVIE, "episodes": 1}),
    ],
    "Zqa Late Announcement": [("Zqa Late Announcement", {**_season(SeasonType.Summer, 2026), **_UNAIRED})],
    "Zqa Coming Finale": [
        ("Zqa Coming Finale", {**_season(SeasonType.Fall, 2025), **_ran(date(2025, 10, 4), date(2025, 12, 20))}),
        ("Zqa Coming Finale 2", {**_season(SeasonType.Fall, 2026), **_AIRING, **_ran(date(2026, 10, 3), date(2026, 12, 26))}),
    ],
    "Zqa Lagging": [
        ("Zqa Lagging", {**_season(SeasonType.Spring, 2026), **_AIRING, **_ran(date(2026, 4, 3), date(2026, 6, 26))}),
        ("Zqa Lagging Movie", {**_season(SeasonType.Summer, 2026), **_ran(date(2026, 8, 14)), **_MOVIE, "episodes": 1}),
    ],
    "Zqa Finale Today": [("Zqa Finale Today", {**_season(SeasonType.Fall, 2026), **_AIRING, **_ran(date(2026, 10, 4), _TODAY)})],
    "Zqa Year Finish": [("Zqa Year Finish", _season(None, 2024))],
    "Zqa Year Announced": [("Zqa Year Announced", {**_season(None, 2027), **_UNAIRED})],
}

# Each anime's place, newest first, as (finale_on or finale_year, airing_now, sort_season). The
# Year ones, of which MAL gives only the year, sit at its last day. Late Finish
# leads Early Finish, which premiered later in the same season and scores higher, and its side
# story's finale moves it nowhere. Announced Only sits at its closest announcement, Coming
# Finale at its airing season's finale, ahead of today, and Airing Only at today rather than
# its sequel's season — after Finale Today, which ends today and so leads that day's undated
# airing rows, though it scores nothing. Late Announcement's season has passed, so its first day puts it under
# the airing one. Lagging's status still says airing past its finale, so its later movie
# places it. Movie MAL gave no end. Side Later sits at its main story, not its OVA, and
# Finished Airing, whose airing season MAL gives no end, and Finished Announced at their
# finish, not today or their announcement.
_ANIME_AIRED = {
    "Zqa Undated Only": (None, False, "TBA"),
    "Zqa Year Announced": (None, False, "2027"),
    "Zqa Announced Only": (None, False, "Winter 2027"),
    "Zqa Coming Finale": ("2026-12-26", True, None),
    "Zqa Finale Today": ("2026-12-13", True, None),
    "Zqa Airing Only": (None, True, None),
    "Zqa Late Finish": ("2026-12-12", False, None),
    "Zqa Early Finish": ("2026-09-20", False, None),
    "Zqa Lagging": ("2026-08-14", False, None),
    "Zqa Late Announcement": (None, False, "Summer 2026"),
    "Zqa Year Finish": (2024, False, None),
    "Zqa Movie": ("2024-08-30", False, None),
    "Zqa Finished Announced": ("2020-12-19", False, None),
    "Zqa Side Later": ("2019-06-29", False, None),
    "Zqa Finished Airing": ("2017-06-20", False, None),
    "Zqa Nothing": (None, False, None),
}
_ANIME_AIRED_DESC = list(_ANIME_AIRED)

# Each media at its own place, newest first: every announcement at its season's first day,
# an airing media at its finale, else today, the side stories included.
_MEDIA_AIRED_DESC = [
    "Zqa Undated Only", "Zqa Finished Announced 2", "Zqa Airing Only 2", "Zqa Year Announced", "Zqa Announced Only 2",
    "Zqa Announced Only",
    "Zqa Coming Finale 2", "Zqa Late Finish Side", "Zqa Finale Today", "Zqa Airing Only", "Zqa Finished Airing 2",
    "Zqa Late Finish",
    "Zqa Early Finish", "Zqa Lagging Movie", "Zqa Late Announcement", "Zqa Lagging", "Zqa Coming Finale",
    "Zqa Side Later OVA", "Zqa Year Finish", "Zqa Movie", "Zqa Finished Announced", "Zqa Side Later", "Zqa Finished Airing",
    "Zqa Nothing",
]


@pytest.mark.parametrize(("url", "params", "expected"), [
    (ANIME_SEARCH_URL, {}, _ANIME_AIRED_DESC),
    (ANIME_SEARCH_URL, {"sort_dir": "asc"}, [*reversed(_ANIME_AIRED_DESC[:-1]), _ANIME_AIRED_DESC[-1]]),
    (MEDIA_SEARCH_URL, {}, _MEDIA_AIRED_DESC),
], ids=["anime_desc", "anime_asc", "media"])
async def test_aired_sort_is_the_main_story_latest_finale(
    client, user_auth_headers, db_session, pinned_today, url, params, expected,
):
    """Newest first by default; ascending reverses every dated row, and the row without a
    date stays last. A media sits at its own place, side stories included."""
    await _make_franchises(db_session, _AIRED_FIXTURE, mal_id=87671, in_season=False)
    ordered = await _ordered_fixture_titles(
        client, user_auth_headers, url=url, expect=set(expected), in_season=False, query="zqa", sort="aired", **params,
    )
    assert ordered == expected


@pytest.mark.parametrize(("key", "first_day"), [
    (20261, date(2026, 1, 1)), (20262, date(2026, 4, 1)), (20263, date(2026, 7, 1)), (20264, date(2026, 10, 1)),
    (20265, date(2026, 12, 31)), (search_filters.TBA_SEASON_KEY, date.max),
], ids=["winter", "spring", "summer", "fall", "bare_year", "tba"])
async def test_an_announcement_sits_at_its_day_on_the_timeline(db_session, key, first_day):
    assert await db_session.scalar(select(search_filters._season_start(literal(key)))) == first_day


async def test_aired_rows_carry_the_place_each_sits_at(client, user_auth_headers, db_session, pinned_today):
    """The date where one decides the place, and whether its season airs, an anime finished
    and airing included, else whether it airs, else its announcement's season. Against the
    order the SQL key gives the same fixture above, so the two readings can't part."""
    await _make_franchises(db_session, _AIRED_FIXTURE, mal_id=87691, in_season=False)
    rows = await _fixture_rows(
        client, user_auth_headers, url=ANIME_SEARCH_URL, expect=set(_ANIME_AIRED), in_season=False,
        query="zqa", sort="aired",
    )
    assert {
        row["title"]: (row["finale_on"] or row["finale_year"], row["airing_now"], row["sort_season"]) for row in rows
    } == _ANIME_AIRED


@_BOTH_VIEWS
async def test_a_finish_in_the_running_year_sits_no_later_than_today(
    client, user_auth_headers, db_session, pinned_today, url,
):
    """The year's last day is still ahead, and would put a finished show above a finale to come."""
    await _make_franchises(db_session, {
        "Zqy Yesterday": [("Zqy Yesterday", _ran(date(2026, 10, 1), date(2026, 12, 12)))],
        "Zqy This Year": [("Zqy This Year", _season(None, 2026))],
        "Zqy Tomorrow": [("Zqy Tomorrow", {**_AIRING, **_ran(date(2026, 10, 1), date(2026, 12, 14))})],
    }, mal_id=87711, in_season=False)
    rows = await _fixture_rows(
        client, user_auth_headers, url=url, expect={"Zqy Yesterday", "Zqy This Year", "Zqy Tomorrow"}, in_season=False,
        query="zqy", sort="aired",
    )
    assert [(row["title"], row["finale_on"], row["finale_year"]) for row in rows] == [
        ("Zqy Tomorrow", "2026-12-14", None), ("Zqy This Year", None, 2026), ("Zqy Yesterday", "2026-12-12", None),
    ]


@_BOTH_VIEWS
async def test_an_end_given_only_as_a_year_places_a_finish_there(client, user_auth_headers, db_session, pinned_today, url):
    """At the year's last day, or today in the running one, and never at the premiere, dated or a
    year itself. A season still airing sits at today, as without any end."""
    await _make_franchises(db_session, {
        "Zqw Tomorrow": [("Zqw Tomorrow", {**_AIRING, **_ran(date(2026, 10, 1), date(2026, 12, 14))})],
        "Zqw Airing": [("Zqw Airing", {**_AIRING, **_ran(date(2026, 10, 5)), "aired_to_year": 2027})],
        "Zqw This Year": [("Zqw This Year", {**_ran(date(2026, 1, 9)), "aired_to_year": 2026})],
        "Zqw Yesterday": [("Zqw Yesterday", _ran(date(2026, 10, 1), date(2026, 12, 12)))],
        "Zqw Spring": [("Zqw Spring", {**_ran(date(2023, 4, 27)), "aired_to_year": 2023})],
        "Zqw Winter": [("Zqw Winter", _ran(date(2023, 10, 1), date(2023, 12, 20)))],
        "Zqw Long": [("Zqw Long", {**_season(None, 1995), "aired_to_year": 2002})],
        "Zqw Short": [("Zqw Short", _ran(date(2002, 1, 10), date(2002, 3, 28)))],
    }, mal_id=87741, in_season=False)
    expected = [
        ("Zqw Tomorrow", "2026-12-14", None, True), ("Zqw This Year", None, 2026, False), ("Zqw Airing", None, None, True),
        ("Zqw Yesterday", "2026-12-12", None, False),
        ("Zqw Spring", None, 2023, False), ("Zqw Winter", "2023-12-20", None, False),
        ("Zqw Long", None, 2002, False), ("Zqw Short", "2002-03-28", None, False),
    ]
    rows = await _fixture_rows(
        client, user_auth_headers, url=url, expect={title for title, *_ in expected}, in_season=False, query="zqw", sort="aired",
    )
    assert [(row["title"], row["finale_on"], row["finale_year"], row["airing_now"]) for row in rows] == expected


@pytest.mark.parametrize("sort", [s for s in SortKey if s != SortKey.RELEVANCE])
async def test_a_row_deleted_since_the_search_has_an_empty_sort_value(db_session, sort):
    """The search reads each hit's value by its id, so a missing one would end in a 500."""
    values = await sort_values(db_session, sort, "", [-1], -1, per_anime=True, name_language=NameLanguage.english)
    assert values == {-1: SortValueFields()}


async def test_within_one_year_a_dated_finish_beats_a_year(client, user_auth_headers, db_session, pinned_today):
    """An anime sits at the date where MAL gives one in the latest year, a passed finale of a season
    still airing included, and at a year only when that is later."""
    await _make_franchises(db_session, {
        "Zqu Lagging": [
            ("Zqu Lagging", {**_AIRING, **_ran(date(2026, 7, 1), date(2026, 9, 20))}),
            ("Zqu Lagging 2", {**_ran(date(2026, 2, 1)), "aired_to_year": 2026}),
        ],
        "Zqu Later": [
            ("Zqu Later", _ran(date(2021, 1, 5), date(2021, 3, 20))), ("Zqu Later 2", {**_ran(date(2021, 4, 1)), "aired_to_year": 2022}),
        ],
        "Zqu Same": [
            ("Zqu Same", _ran(date(2022, 1, 5), date(2022, 3, 20))), ("Zqu Same 2", {**_ran(date(2021, 4, 1)), "aired_to_year": 2022}),
        ],
    }, mal_id=87751, in_season=False)
    rows = await _fixture_rows(
        client, user_auth_headers, url=ANIME_SEARCH_URL, expect={"Zqu Lagging", "Zqu Later", "Zqu Same"}, in_season=False,
        query="zqu", sort="aired",
    )
    assert [(row["title"], row["finale_on"], row["finale_year"], row["airing_now"]) for row in rows] == [
        ("Zqu Lagging", "2026-09-20", None, True), ("Zqu Later", None, 2022, False), ("Zqu Same", "2022-03-20", None, False),
    ]


@_BOTH_VIEWS
@pytest.mark.parametrize(("seasons", "expected"), [
    (["1904"], {"Zqs Bare"}),
    (["Winter 1904"], {"Zqs Winter"}),
    (["Winter 1904", "1904"], {"Zqs Bare", "Zqs Winter"}),
], ids=["bare_year", "season", "both"])
async def test_a_bare_year_finds_only_what_has_no_season(client, user_auth_headers, db_session, url, seasons, expected):
    await _make_franchises(db_session, {
        "Zqs Bare": [("Zqs Bare", _season(None, 1904))],
        "Zqs Winter": [("Zqs Winter", _season(SeasonType.Winter, 1904))],
        "Zqs None": [("Zqs None", {})],
    }, mal_id=87721, in_season=False)
    await _fixture_rows(client, user_auth_headers, url=url, expect=expected, in_season=False, anime_season=seasons)


CLIENT_SEARCH = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "utils" / "search.ts"


def _client_sort_keys(name: str) -> set[str]:
    """The keys of `search.ts`' one-line `SortKey[]` constant `name`: anchored and
    `export`-pinned, as test_ratings.py reads `ratingLimits.ts`."""
    match = re.search(rf"^export const {name}: SortKey\[\] = \[(.*)\];$", CLIENT_SEARCH.read_text(), re.M)
    assert match, f"no {name} line in {CLIENT_SEARCH}"
    return {key.strip(" '") for key in match.group(1).split(",")}


def test_the_search_menu_knows_which_sorts_ascend():
    """The menu names a sort's direction before the backend has ordered anything, so its
    default directions must be the backend's."""
    assert _client_sort_keys("ASCENDING_SORTS") == {key.value for key in ASCENDING_SORTS}


def test_the_search_menu_knows_which_sorts_take_no_direction():
    """A key the menu offers a direction for must take one here, and one it offers none for
    must ignore a direction a link carries, or the link lists what the menu can't name."""
    assert _client_sort_keys("UNDIRECTED_SORTS") == {key.value for key in UNDIRECTED_SORTS}


_CLIENT_SEE_ALL = re.compile(r"^export const SEE_ALL_LIMIT = (\d+);$", re.M)


def test_a_search_see_all_asks_for_the_whole_search():
    """The see-all reads "+" at its limit on the premise that the limit is the endpoint's own."""
    match = _CLIENT_SEE_ALL.search(CLIENT_SEARCH.read_text())
    assert match, f"no SEE_ALL_LIMIT line in {CLIENT_SEARCH}"
    assert int(match.group(1)) == MAX_SEARCH_LIMIT


_CLIENT_GENRE_GROUPS = re.compile(r"^export const MAX_GENRE_GROUPS = (\d+);$", re.M)


def test_the_sheet_offers_the_genre_groups_the_search_takes():
    """A group the sheet lets the user add past the cap would fail the whole search."""
    match = _CLIENT_GENRE_GROUPS.search(CLIENT_SEARCH.read_text())
    assert match, f"no MAX_GENRE_GROUPS line in {CLIENT_SEARCH}"
    assert int(match.group(1)) == MAX_GENRE_GROUPS


# ---------------------------------------------------------------------------
# What a row is sorted by, carried for the card
# ---------------------------------------------------------------------------

def _own_season(columns: dict) -> str | None:
    if "anime_season_name" in columns:
        return search_filters.season_filter(columns["anime_season_name"], columns["anime_season_year"])
    return "TBA" if columns.get("airing_status") == AIRING_STATUS_NOT_YET_AIRED else None


@pytest.mark.parametrize(("url", "seasons"), [
    (ANIME_SEARCH_URL, _ANIME_RELEASE_SEASONS),
    (MEDIA_SEARCH_URL, {title: _own_season(columns) for media in _RELEASE_FIXTURE.values() for title, columns in media}),
], ids=["anime", "media"])
async def test_release_rows_carry_the_season_each_sits_at(client, user_auth_headers, db_session, url, seasons):
    await _make_franchises(db_session, _RELEASE_FIXTURE, mal_id=87691, in_season=False)
    rows = await _fixture_rows(
        client, user_auth_headers, url=url, expect=set(seasons), in_season=False, query="zqv", sort="release",
    )
    assert {row["title"]: row["sort_season"] for row in rows} == seasons


@_BOTH_VIEWS
@pytest.mark.parametrize("params", [{}, {"sort": "top_rated"}], ids=["no_query", "top_rated"])
async def test_top_rated_rows_carry_their_badge(client, user_auth_headers, db_session, score_set, url, params):
    """The number the detail page's "Top N%" badge reads, for every row."""
    rows = await _fixture_rows(client, user_auth_headers, url=url, expect=_SCORE_TITLES, **params)
    shown = {row["title"]: row["score_top_percent"] for row in rows}
    assert shown == await _badges(db_session, url, _SCORE_TITLES)
    assert any(shown.values())


@_BOTH_VIEWS
@pytest.mark.parametrize("params", [
    {"sort": "score"}, {"sort": "title"}, {"sort": "relevance", "query": "sort"},
], ids=["score", "title", "query_match_order"])
async def test_other_sorts_carry_no_sort_value(client, user_auth_headers, db_session, score_set, url, params):
    """A query keeps its own match order, so even relevance is no top rated there. One row
    is the caller's own, so a rating filled under every sort would show."""
    uuids = await _media_uuids(db_session, [_BALANCED])
    await rate_media(client, user_auth_headers, uuids[_BALANCED], _DONE, 8.0)
    rows = await _fixture_rows(client, user_auth_headers, url=url, expect=_SCORE_TITLES, **params)
    fields = ("score_top_percent", "sort_season", "finale_on", "finale_year", "airing_now", "your_rating")
    assert all(row[field] is None for row in rows for field in fields)


@_BOTH_VIEWS
async def test_rows_carry_when_they_were_added(client, user_auth_headers, db_session, score_set, url):
    """Stamped apart from `modified_at`, which the fixture's own transaction sets to the
    same instant."""
    added = datetime(2001, 2, 3, tzinfo=UTC)
    model = _grain(url)
    await db_session.execute(update(model).where(model.title.in_(_SCORE_TITLES)).values(created_at=added))
    rows = await _fixture_rows(client, user_auth_headers, url=url, expect=_SCORE_TITLES)
    assert {datetime.fromisoformat(row["added_at"]) for row in rows} == {added}


def _added(month: int, day: int) -> dict:
    return {"created_at": datetime(2026, month, day, tzinfo=UTC)}


_OVA = {"media_type": MediaType.OVA}

# Anime → its media, every title holding "Zqn", each media stamped with when it joined the
# library. Older's newest announcement is a TV entry inserted before its older movie, so the
# date decides, not the id; Side's side-story OVA and aired entry joined after everything
# else and count for nothing. The anime rows themselves are stamped in the reverse of the
# announced order, so newest added would order them the other way.
_ANNOUNCED_FIXTURE = {
    "Zqn Nothing": [("Zqn Nothing", _added(10, 10))],
    "Zqn Side": [
        ("Zqn Side", _added(10, 10)),
        ("Zqn Side OVA", {**_UNAIRED, **_SIDE, **_OVA, **_added(10, 10)}),
        ("Zqn Side 2", {**_UNAIRED, **_added(8, 1)}),
    ],
    "Zqn Older": [
        ("Zqn Older", _added(1, 1)),
        ("Zqn Older 2", {**_UNAIRED, **_added(10, 1)}),
        ("Zqn Older 3", {**_UNAIRED, **_MOVIE, **_added(9, 1)}),
    ],
    "Zqn Newest": [("Zqn Newest", _added(1, 1)), ("Zqn Newest 2", {**_UNAIRED, **_MOVIE, **_added(10, 9)})],
}
# When each anime's newest announcement joined, and that announcement's type.
_ANIME_ANNOUNCED = {
    "Zqn Newest": (datetime(2026, 10, 9, tzinfo=UTC), "Movie"),
    "Zqn Older": (datetime(2026, 10, 1, tzinfo=UTC), "TV"),
    "Zqn Side": (datetime(2026, 8, 1, tzinfo=UTC), "TV"),
    "Zqn Nothing": (None, None),
}


@pytest.fixture
async def announced_set(db_session):
    for offset, (title, media) in enumerate(_ANNOUNCED_FIXTURE.items()):
        await _make_anime(
            db_session, mal_id=87711 + offset, title=title, in_season=False,
            **_added(2, len(_ANNOUNCED_FIXTURE) - offset),
            media=[{"title": media_title, **columns} for media_title, columns in media],
        )


@pytest.mark.parametrize("sort_dir", [None, "asc"], ids=["desc", "asc"])
async def test_announced_sort_is_the_newest_main_story_announcement(
    client, user_auth_headers, announced_set, sort_dir,
):
    """Newest first by default; ascending reverses the announced rows, and an anime with
    nothing announced stays last. Each hit carries the moment it is ordered by, and the type
    of the announcement that moment dates."""
    params = {"sort": "announced"} | ({"sort_dir": sort_dir} if sort_dir else {})
    rows = await _fixture_rows(
        client, user_auth_headers, url=ANIME_SEARCH_URL, expect=set(_ANIME_ANNOUNCED),
        in_season=False, query="zqn", **params,
    )
    announced = list(_ANIME_ANNOUNCED)[:-1]
    assert [row["title"] for row in rows] == [*(reversed(announced) if sort_dir else announced), "Zqn Nothing"]
    assert {
        row["title"]: (row["announced_at"] and datetime.fromisoformat(row["announced_at"]), row["announced_type"])
        for row in rows
    } == _ANIME_ANNOUNCED


async def test_an_announcement_is_compared_against_the_main_story_alone(client, user_auth_headers, announced_set):
    """A side story's type stays out of what the announced type is measured against, or a
    franchise with more OVAs than seasons would name every new TV season as unusual."""
    rows = await _fixture_rows(
        client, user_auth_headers, url=ANIME_SEARCH_URL, expect=set(_ANIME_ANNOUNCED),
        in_season=False, query="zqn", sort="announced",
    )
    side = next(row for row in rows if row["title"] == "Zqn Side")
    assert {t["media_type"] for t in side["media_types"]} == {"TV", "OVA"}
    assert side["main_story_types"] == [{"media_type": "TV", "count": 2}]


async def test_announced_sort_at_the_media_grain_is_each_announcement(client, user_auth_headers, announced_set):
    """A main-story announcement sits at when it joined; a side story's or an aired
    entry's does not count, however recent."""
    titles = {title for media in _ANNOUNCED_FIXTURE.values() for title, _ in media}
    rows = await _fixture_rows(
        client, user_auth_headers, url=MEDIA_SEARCH_URL, expect=titles, in_season=False, query="zqn", sort="announced",
    )
    assert [row["title"] for row in rows][:4] == ["Zqn Newest 2", "Zqn Older 2", "Zqn Older 3", "Zqn Side 2"]
    assert all(row["announced_at"] is None for row in rows[4:])


# ---------------------------------------------------------------------------
# With sequels, top N%, and any/all genres and studios
# ---------------------------------------------------------------------------


# Anime → its media (title, columns); Main and finished unless the columns say otherwise.
_SEQUELS_FIXTURE = {
    "Upm Continued": [("Upm Continued", {}), ("Upm Continued 2", _UNAIRED)],
    "Upm Airing": [
        ("Upm Airing", _AIRING),
        ("Upm Airing Alt", {**_UNAIRED, "relation_type": RelationType.AlternativeVersion}),
    ],
    "Upm Side": [("Upm Side", {}), ("Upm Side OVA", {**_UNAIRED, **_SIDE})],
    "Upm Seasons": [("Upm Seasons", {}), ("Upm Seasons 2", {}), ("Upm Seasons OVA", {**_UNAIRED, **_SIDE})],
    "Upm New": [("Upm New", _UNAIRED)],
    "Upm First": [("Upm First", _AIRING)],
    "Upm Done": [("Upm Done", {})],
}


@pytest.fixture
async def sequels_set(db_session):
    await _make_franchises(db_session, _SEQUELS_FIXTURE, mal_id=87701)


@pytest.mark.parametrize(("url", "params", "expected"), [
    (ANIME_SEARCH_URL, {"with_sequels": True}, {"Upm Continued", "Upm Airing", "Upm Seasons"}),
    (ANIME_SEARCH_URL, {"with_sequels": False}, {"Upm Side", "Upm New", "Upm First", "Upm Done"}),
    (ANIME_SEARCH_URL, CONTINUATIONS, {"Upm Continued", "Upm Airing"}),
    (ANIME_SEARCH_URL, {**CONTINUATIONS, "with_sequels": False}, {"Upm New"}),
    (ANIME_SEARCH_URL, {"with_sequels": False, "airing_status": AIRING_STATUS_NOT_YET_AIRED}, {"Upm New", "Upm Side"}),
    (ANIME_SEARCH_URL, {"with_sequels": False, "airing_status": AIRING_STATUS_CURRENTLY_AIRING}, {"Upm First"}),
    (MEDIA_SEARCH_URL, {"with_sequels": True}, {
        "Upm Continued", "Upm Continued 2", "Upm Airing", "Upm Airing Alt",
        "Upm Seasons", "Upm Seasons 2", "Upm Seasons OVA",
    }),
    (ANIME_SEARCH_URL, {}, set(_SEQUELS_FIXTURE)),
], ids=["only", "none", "continuations", "new_announcements", "none_any_announced", "first_season_airing",
        "media", "any"])
async def test_with_sequels_counts_main_story_entries(client, user_auth_headers, sequels_set, url, params, expected):
    """Continued (finished, then a season announced) and Airing (airing, then an alternative
    version announced — main story too) have more than one main-story entry, and so does
    Seasons, whose only announcement is a side story. Side's second entry is a side story,
    and New, First and Done hold one. It reads no status, so it
    composes with the airing status filter: with Not yet aired under Main it keeps the
    continuations or the new announcements, and None with Currently Airing keeps a first
    season airing. The media grain keeps every media of an anime with sequels."""
    await _ordered_fixture_titles(client, user_auth_headers, url=url, expect=expected, **params)


_TOP_ANCHOR, _TOP_HIGH, _TOP_MID, _TOP_UNSCORED = "Topp Anchor", "Topp High", "Topp Mid", "Topp Unscored"
_TOP_FIXTURE = [_TOP_ANCHOR, _TOP_HIGH, _TOP_MID, _TOP_UNSCORED]


@pytest.fixture
async def top_percent_set(db_session):
    """Two scored rows and an unscored one in the sentinel season, and outside it an
    anchor that outranks any real title. The anchor counts toward every rank, so a
    ranking over only the rows a search selects disagrees with the badge.

    Three scored rows, so on the suite's own database, where they are the whole catalogue, every badge but
    the worst depends on rounding up: 34, 67 (and 100)."""
    await _make_anime(
        db_session, mal_id=87711, title=_TOP_ANCHOR, in_season=False,
        media=[{"title": _TOP_ANCHOR, "score": 10.0, "scored_by": 100_000_000}],
    )
    rows = [(_TOP_HIGH, 9.5, 1_000_000), (_TOP_UNSCORED, None, 0), (_TOP_MID, 7.5, 50_000)]
    for offset, (title, score, votes) in enumerate(rows):
        await _make_single(db_session, mal_id=87712 + offset, title=title, score=score, scored_by=votes)


async def _ids(db_session, model: type[Anime] | type[Media], titles) -> dict[str, int]:
    return dict((await db_session.execute(select(model.title, model.id).where(model.title.in_(titles)))).all())


def _grain(url: str) -> type[Anime] | type[Media]:
    return Anime if url == ANIME_SEARCH_URL else Media


async def _badges(db_session, url: str, titles=_TOP_FIXTURE) -> dict[str, int | None]:
    """Each fixture row's "Top N%" badge, read through the badge's DAO."""
    dao = AnimeDAO() if url == ANIME_SEARCH_URL else MediaDAO()
    ids = await _ids(db_session, _grain(url), titles)
    return {title: await dao.score_top_percent(db_session, id_) for title, id_ in ids.items()}


async def _badges_by_hand(db_session, url: str) -> dict[str, int | None]:
    """The badges counted out in Python over the whole catalogue's scored rows. The
    ranked population is written out here again rather than taken from
    `top_percent_ranking`: shared, a ranking scoped to fewer rows would pass."""
    if url == ANIME_SEARCH_URL:
        mean_score = weighted_mean_score_expr()
        stmt = (
            select(Media.anime_id, weighted_score_expr(mean_score, weighted_mean_votes_expr()))
            .group_by(Media.anime_id).having(mean_score.is_not(None))
        )
    else:
        stmt = select(Media.id, weighted_score_expr(Media.score, Media.scored_by)).where(Media.score.is_not(None))
    metrics = dict((await db_session.execute(stmt)).all())
    badges: dict[str, int | None] = {}
    for title, id_ in (await _ids(db_session, _grain(url), _TOP_FIXTURE)).items():
        if id_ not in metrics:
            badges[title] = None
            continue
        rank = 1 + sum(metric > metrics[id_] for metric in metrics.values())
        badges[title] = -(-rank * 100 // len(metrics))
    return badges


@_BOTH_VIEWS
async def test_top_percent_keeps_exactly_the_badges_it_names(client, user_auth_headers, db_session, top_percent_set, url):
    """N keeps every row whose badge reads N% or better: Mid at its own badge, not one
    point below. The badges are checked against a count by hand first, since the filter
    and the badge share one expression and would agree on any rounding. The anchor tops
    every catalogue, so it also pins the best rank to 1 + 0 better rows."""
    badges = await _badges(db_session, url)
    assert badges == await _badges_by_hand(db_session, url)
    assert badges[_TOP_UNSCORED] is None
    mid = badges[_TOP_MID]
    assert mid is not None and mid > 1

    in_season = {title: badge for title, badge in badges.items() if title != _TOP_ANCHOR}
    for top_percent in (mid, mid - 1, 100):
        expected = {title for title, badge in in_season.items() if badge is not None and badge <= top_percent}
        await _ordered_fixture_titles(
            client, user_auth_headers, url=url, expect=expected, top_percent=top_percent,
        )


_GENRE_A, _GENRE_B, _GENRE_C = "Gmode Genre A", "Gmode Genre B", "Gmode Genre C"
_GENRE_FIXTURE = {
    "Gmode Both": [_GENRE_A, _GENRE_B],
    "Gmode Only A": [_GENRE_A],
    "Gmode Only B": [_GENRE_B],
    "Gmode A and C": [_GENRE_A, _GENRE_C],
    "Gmode Neither": [],
}


@_BOTH_VIEWS
@pytest.mark.parametrize(("genres", "expected"), [
    (genres_param({"mode": "any", "include": [_GENRE_A, _GENRE_B]}),
     {"Gmode Both", "Gmode Only A", "Gmode Only B", "Gmode A and C"}),
    (genres_param({"mode": "all", "include": [_GENRE_A, _GENRE_B]}), {"Gmode Both"}),
    (genres_param({"include": [_GENRE_A, _GENRE_B]}), {"Gmode Both"}),
    # Neither carries no genre at all, so only the outer join keeps it.
    (genres_param({"exclude": [_GENRE_C]}), {"Gmode Both", "Gmode Only A", "Gmode Only B", "Gmode Neither"}),
    (genres_param({"include": [_GENRE_A], "exclude": [_GENRE_C]}), {"Gmode Both", "Gmode Only A"}),
    (genres_param({"include": [_GENRE_A], "exclude": [_GENRE_B, _GENRE_C]}), {"Gmode Only A"}),
    # Not both: only a row carrying B and C together goes, and none here does.
    (genres_param({"include": [_GENRE_A], "exclude_mode": "all", "exclude": [_GENRE_B, _GENRE_C]}),
     {"Gmode Both", "Gmode Only A", "Gmode A and C"}),
    (genres_param({"include": [_GENRE_A, _GENRE_B]}, {"include": [_GENRE_C]}, mode="any"),
     {"Gmode Both", "Gmode A and C"}),
    # A and C reaches through the first group: the second's exclusion stays in its group.
    (genres_param({"include": [_GENRE_C]}, {"include": [_GENRE_A], "exclude": [_GENRE_C]}, mode="any"),
     {"Gmode A and C", "Gmode Both", "Gmode Only A"}),
    (genres_param({"mode": "any", "include": [_GENRE_A, _GENRE_B]}, {"exclude": [_GENRE_C]}),
     {"Gmode Both", "Gmode Only A", "Gmode Only B"}),
], ids=["any", "all", "default_all", "without_only", "with_and_without", "without_any", "without_all", "groups_any",
        "without_stays_in_its_group", "groups_all"])
async def test_genre_groups_match_the_expression(
    client, user_auth_headers, db_session, url, genres, expected,
):
    """One media per anime, so each genre it carries is its anime's majority."""
    rows = {name: Genre(name=name, genre_type=GenreType.Genres, description="mode test")
            for name in (_GENRE_A, _GENRE_B, _GENRE_C)}
    db_session.add_all(rows.values())
    await db_session.flush()
    for offset, title in enumerate(_GENRE_FIXTURE):
        await _make_anime(db_session, mal_id=87721 + offset, title=title)
    media_ids = await _ids(db_session, Media, _GENRE_FIXTURE)
    db_session.add_all(
        MediaGenre(media_id=media_ids[title], genre_id=rows[name].id)
        for title, names in _GENRE_FIXTURE.items() for name in names
    )
    await db_session.flush()
    await _ordered_fixture_titles(client, user_auth_headers, url=url, expect=expected, genres=genres)


_STUDIO_X, _STUDIO_Y = "Smode Studio X", "Smode Studio Y"

_STUDIO_FIXTURE = {
    "Smode Both": [("Smode Both", {})],
    "Smode Only X": [("Smode Only X", {}), ("Smode Only X 2", {})],
    "Smode Split": [("Smode Split", {}), ("Smode Split Movie", _MOVIE)],
    "Smode Neither": [("Smode Neither", {})],
}
# Media → its studios. Only X has two media, both by X, so an anime counting media
# instead of studios would reach two.
_STUDIO_CREDITS = {
    "Smode Both": [_STUDIO_X, _STUDIO_Y],
    "Smode Only X": [_STUDIO_X],
    "Smode Only X 2": [_STUDIO_X],
    "Smode Split": [_STUDIO_X],
    "Smode Split Movie": [_STUDIO_Y],
}


@pytest.fixture
async def studio_mode_set(db_session):
    studios = {name: Studio(name=name) for name in (_STUDIO_X, _STUDIO_Y)}
    db_session.add_all(studios.values())
    await db_session.flush()
    await _make_franchises(db_session, _STUDIO_FIXTURE, mal_id=87731)
    media_ids = await _ids(db_session, Media, _STUDIO_CREDITS)
    db_session.add_all(
        MediaStudio(media_id=media_ids[title], studio_id=studios[name].id)
        for title, names in _STUDIO_CREDITS.items() for name in names
    )
    await db_session.flush()


@pytest.mark.parametrize(("url", "mode", "expected"), [
    (ANIME_SEARCH_URL, "any", {"Smode Both", "Smode Only X", "Smode Split"}),
    (ANIME_SEARCH_URL, "all", {"Smode Both", "Smode Split"}),
    (MEDIA_SEARCH_URL, "any", {"Smode Both", "Smode Only X", "Smode Only X 2", "Smode Split", "Smode Split Movie"}),
    (MEDIA_SEARCH_URL, "all", {"Smode Both"}),
], ids=["anime_any", "anime_all", "media_any", "media_all"])
async def test_studio_mode_needs_one_or_every_selected_studio(
    client, user_auth_headers, studio_mode_set, url, mode, expected,
):
    """An anime carries the studios of all its media together: Split's two media, one
    by each, make it a match for both."""
    await _ordered_fixture_titles(
        client, user_auth_headers, url=url, expect=expected, studio_name=[_STUDIO_X, _STUDIO_Y], studio_mode=mode,
    )


@pytest.mark.parametrize(("studios", "expected"), [
    ([_STUDIO_X, _STUDIO_Y], {"any": {"Smode Both", "Smode Only X", "Smode Split"}, "all": {"Smode Both"}}),
    ([_STUDIO_X], {"any": {"Smode Both", "Smode Only X", "Smode Split"}, "all": {"Smode Both", "Smode Only X", "Smode Split"}}),
    ([_STUDIO_Y], {"any": {"Smode Both"}, "all": {"Smode Both"}}),
], ids=["x_and_y", "x", "y"])
async def test_studio_mode_counts_only_the_media_the_other_filters_match(
    client, user_auth_headers, studio_mode_set, studios, expected,
):
    """With type TV, an anime's studios are those of its TV media: Split's Y made only
    its movie, so Split is no TV by both. One studio then means the same in either
    mode, as it should."""
    for mode, titles in expected.items():
        await _ordered_fixture_titles(
            client, user_auth_headers, url=ANIME_SEARCH_URL, expect=titles,
            studio_name=studios, studio_mode=mode, media_type="TV",
        )


# ---------------------------------------------------------------------------
# The caller's own ratings and watchlist
# ---------------------------------------------------------------------------

_DONE, _HOLD, _DROP = "completed", "on_hold", "dropped"


async def _media_uuids(db_session, titles) -> dict[str, UUID]:
    return dict((await db_session.execute(select(Media.title, Media.uuid).where(Media.title.in_(titles)))).all())


async def _make_rated(db_session, client, headers, fixture: dict, *, mal_id: int) -> None:
    """`_make_franchises` over `fixture`, whose media are `(title, columns, status)`,
    each media with a status rated with it."""
    await _make_franchises(
        db_session, {anime: [(title, columns) for title, columns, _ in media] for anime, media in fixture.items()},
        mal_id=mal_id,
    )
    statuses = {title: status for media in fixture.values() for title, _, status in media if status}
    uuids = await _media_uuids(db_session, statuses)
    for title, status in statuses.items():
        await rate_media(client, headers, uuids[title], status)


# Anime → its media (title, columns, the caller's watch status); Main and finished unless
# the columns say otherwise.
_RATED_FIXTURE = {
    "Rst Unrated": [("Rst Unrated", {}, None)],
    "Rst Progress": [("Rst Progress", {}, _DONE), ("Rst Progress 2", {}, None)],
    "Rst Side Only": [("Rst Side Only", {}, None), ("Rst Side Only OVA", _SIDE, _DONE)],
    "Rst Main": [("Rst Main", {}, _DONE), ("Rst Main OVA", _SIDE, None)],
    "Rst All": [("Rst All", {}, _DONE), ("Rst All OVA", _SIDE, _DONE)],
    "Rst Dropped": [("Rst Dropped", {}, _DROP), ("Rst Dropped 2", {}, _HOLD)],
    "Rst On Hold": [("Rst On Hold", {}, _HOLD), ("Rst On Hold 2", {}, _DONE)],
    "Rst Side Bailed": [
        ("Rst Side Bailed", {}, _DONE), ("Rst Side Bailed 2", {}, None),
        ("Rst Side Bailed OVA", _SIDE, _DROP), ("Rst Side Bailed Special", _SIDE, _HOLD),
    ],
    "Rst Unaired Main": [("Rst Unaired Main", _UNAIRED, None), ("Rst Unaired Main OVA", _SIDE, _DONE)],
    "Rst Sequel": [("Rst Sequel", {}, _DONE), ("Rst Sequel 2", _UNAIRED, None)],
}

# The anime states, written out by hand. Each precedence case has a row where the other
# order gives another state: Dropped holds an on-hold main too, All is also main-complete.
# Side Bailed dropped and paused only side stories, so it stays in progress; Unaired Main
# has no rateable main, so its finished side story makes it neither main nor all; Sequel's
# announced main can't be rated, so it is all. Untested: dropped and on-hold count only
# rateable mains, which needs a rating on an unaired media — no write path makes one.
_ANIME_STATES = {
    "Rst Unrated": "none", "Rst Progress": "in_progress", "Rst Side Only": "in_progress",
    "Rst Main": "main", "Rst All": "all", "Rst Dropped": "dropped", "Rst On Hold": "on_hold",
    "Rst Side Bailed": "in_progress", "Rst Unaired Main": "in_progress", "Rst Sequel": "all",
}
_MEDIA_STATES = {title: status or "none" for media in _RATED_FIXTURE.values() for title, _, status in media}

# Main and All are listed through a side story only: an anime is listed when any of its
# media is.
_LISTED_MEDIA = {"Rst Unrated", "Rst Progress 2", "Rst Main OVA", "Rst All OVA"}
_LISTED_ANIME = {"Rst Unrated", "Rst Progress", "Rst Main", "Rst All"}


@pytest.fixture
async def rated_set(db_session, client, user_auth_headers):
    await _make_rated(db_session, client, user_auth_headers, _RATED_FIXTURE, mal_id=87801)
    await list_media(client, user_auth_headers, *(await _media_uuids(db_session, _LISTED_MEDIA)).values())


def _personal_expect(states: dict[str, str], listed: set[str], rated=None, watchlisted=None) -> set[str]:
    return {
        title for title, state in states.items()
        if (rated is None or state in rated) and (watchlisted is None or (title in listed) == watchlisted)
    }


def _case_id(params: dict) -> str:
    return "&".join(f"{key}={'+'.join(value) if isinstance(value, list) else value}" for key, value in params.items())


@pytest.mark.parametrize("params", [
    {"rated": ["none"]}, {"rated": ["in_progress"]}, {"rated": ["on_hold"]}, {"rated": ["dropped"]},
    {"rated": ["main"]}, {"rated": ["all"]},
    {"rated": ["none", "main"]}, {"rated": ["in_progress", "on_hold"]},
    {"rated": ["none", "in_progress", "on_hold", "dropped", "main", "all"]},
    {"watchlisted": True}, {"watchlisted": False},
    {"rated": ["none"], "watchlisted": True}, {"rated": ["in_progress"], "watchlisted": True},
    {"rated": ["none", "dropped"], "watchlisted": False}, {"rated": ["all"], "watchlisted": False},
], ids=_case_id)
async def test_anime_rated_states_and_watchlist(client, user_auth_headers, rated_set, params):
    """Each state alone and in unions, listed or not, and both together."""
    await _ordered_fixture_titles(
        client, user_auth_headers, url=ANIME_SEARCH_URL,
        expect=_personal_expect(_ANIME_STATES, _LISTED_ANIME, **params), **params,
    )


@pytest.mark.parametrize("params", [
    {"rated": ["none"]}, {"rated": ["completed"]}, {"rated": ["on_hold"]}, {"rated": ["dropped"]},
    {"rated": ["none", "dropped"]}, {"rated": ["completed", "on_hold"]},
    {"rated": ["none", "completed", "on_hold", "dropped"]},
    {"watchlisted": True}, {"watchlisted": False},
    {"rated": ["none"], "watchlisted": True}, {"rated": ["completed"], "watchlisted": True},
    {"rated": ["completed"], "watchlisted": False},
], ids=_case_id)
async def test_media_rated_states_and_watchlist(client, user_auth_headers, rated_set, params):
    """A media's state is its own rating's watch status, whatever its anime's is."""
    await _ordered_fixture_titles(
        client, user_auth_headers, url=MEDIA_SEARCH_URL,
        expect=_personal_expect(_MEDIA_STATES, _LISTED_MEDIA, **params), **params,
    )


@pytest.mark.parametrize(("url", "rated"), [
    (MEDIA_SEARCH_URL, ["in_progress"]), (MEDIA_SEARCH_URL, ["none", "main"]), (MEDIA_SEARCH_URL, ["all"]),
    (ANIME_SEARCH_URL, ["completed"]),
], ids=["media_in_progress", "media_main", "media_all", "anime_completed"])
async def test_rated_state_of_the_other_grain_is_rejected(client, user_auth_headers, url, rated):
    resp = await client.get(url, params={"rated": rated}, headers=user_auth_headers)
    assert resp.status_code == 400, resp.text


@_BOTH_VIEWS
@pytest.mark.parametrize(("params", "status"), [
    ({}, 200),
    ({"rated": ["none"]}, 403),
    ({"watchlisted": True}, 403),
    ({"watchlisted": False}, 403),
    ({"sort": "your_rating"}, 403),
    ({"search_type": "rating_notes", "query": "izumi"}, 403),
    ({"search_type": "rating_notes"}, 403),
    ({"your_score_min": 5}, 403),
    ({"your_top_percent": 10}, 403),
    ({"sort": "for_you"}, 403),
    ({"recommended": True}, 403),
    ({"recommended": False}, 403),
], ids=["plain", "rated", "watchlisted", "not_watchlisted", "your_rating", "notes", "notes_no_query", "your_score",
        "your_top", "for_you", "recommended", "not_recommended"])
async def test_personal_filters_and_sort_are_closed_to_guests(
    client, restricted_user_auth_headers, url, params, status,
):
    """A guest searches, but has no ratings, notes or watchlist to search by."""
    resp = await client.get(
        url, params={"anime_season": _RANK_SEASON.filter, **params}, headers=restricted_user_auth_headers,
    )
    assert resp.status_code == status, resp.text


@pytest.mark.parametrize(("url", "dao", "method"), [
    (ANIME_SEARCH_URL, anime_search_service.anime_dao, "search_anime_aggregated"),
    (MEDIA_SEARCH_URL, media_search_service.media_dao, "search_media_with_filters"),
], ids=["anime", "media"])
async def test_an_empty_personal_scope_skips_the_search(client, user_auth_headers, monkeypatch, url, dao, method):
    """Nothing dropped, so nothing can match, and no search query runs."""
    async def never(*args, **kwargs):
        raise AssertionError("searched an empty scope")
    monkeypatch.setattr(dao, method, never)
    resp = await client.get(url, params={"rated": ["dropped"]}, headers=user_auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == []


# Anime → its media (title, columns, the caller's rating); Main unless the columns say
# otherwise. Inserted in an order no expected one follows.
_YOURS = {
    "Yr Six": [("Yr Six", {"score": 8.5}, 6.0)],
    "Yr Mixed": [
        ("Yr Mixed", {"score": 8.0}, 9.0), ("Yr Mixed 2", {"score": 8.0}, 5.0),
        ("Yr Mixed Side", {**_SIDE, "score": 6.0}, None),
    ],
    "Yr Unrated": [("Yr Unrated", {"score": 9.0}, None)],
    "Yr Eight": [("Yr Eight", {"score": 7.0}, 8.0)],
}


async def _rate_yours(client, user_headers, admin_headers, db_session) -> None:
    """`_YOURS`, rated by the user as it says — and "Yr Unrated" by the admin alone."""
    await _make_franchises(db_session, {
        anime: [(title, {**columns, "scored_by": 100_000}) for title, columns, _ in media]
        for anime, media in _YOURS.items()
    }, mal_id=87821)
    ratings = {title: rating for media in _YOURS.values() for title, _, rating in media if rating}
    uuids = await _media_uuids(db_session, [*ratings, "Yr Unrated"])
    for title, rating in ratings.items():
        await rate_media(client, user_headers, uuids[title], _DONE, rating)
    await rate_media(client, admin_headers, uuids["Yr Unrated"], _DONE, 10.0)


@pytest.mark.parametrize(("url", "yours"), [
    (ANIME_SEARCH_URL, {"Yr Six": 6.0, "Yr Mixed": 7.0, "Yr Eight": 8.0, "Yr Unrated": None}),
    (MEDIA_SEARCH_URL, {
        "Yr Six": 6.0, "Yr Mixed": 9.0, "Yr Mixed 2": 5.0, "Yr Mixed Side": None, "Yr Eight": 8.0,
        "Yr Unrated": None,
    }),
], ids=["anime", "media"])
async def test_your_rating_rows_carry_the_value_they_sort_by(
    client, user_auth_headers, admin_auth_headers, db_session, url, yours,
):
    """The anime grain's mean over its rated media, the media's own rating, and nothing
    for a row only someone else rated."""
    await _rate_yours(client, user_auth_headers, admin_auth_headers, db_session)
    rows = await _fixture_rows(client, user_auth_headers, url=url, expect=set(yours), sort="your_rating")
    assert {row["title"]: row["your_rating"] for row in rows} == yours


@pytest.mark.parametrize(("url", "descending", "unrated"), [
    (ANIME_SEARCH_URL, ["Yr Eight", "Yr Mixed", "Yr Six"], ["Yr Unrated"]),
    (MEDIA_SEARCH_URL, ["Yr Mixed", "Yr Eight", "Yr Six", "Yr Mixed 2"], ["Yr Unrated", "Yr Mixed Side"]),
], ids=["anime", "media"])
@pytest.mark.parametrize("sort_dir", [None, "desc", "asc"], ids=["default", "desc", "asc"])
async def test_your_rating_sorts_by_the_callers_mean(
    client, user_auth_headers, admin_auth_headers, db_session, url, descending, unrated, sort_dir,
):
    """An anime sorts at the mean of the caller's ratings over its rated media: Mixed's 9
    and 5 make 7, between Eight and Six, where the max, min, sum or an unrated side
    story counted as 0 would put it elsewhere. A media sorts at its own rating. Top rated
    runs the other way (Unrated, Six, Mixed, Eight). Unrated rows come last both ways —
    Unrated although the admin rated it 10 — in the weighted score's order."""
    await _rate_yours(client, user_auth_headers, admin_auth_headers, db_session)
    expected = [*(reversed(descending) if sort_dir == "asc" else descending), *unrated]
    params = {"sort": "your_rating"} | ({"sort_dir": sort_dir} if sort_dir else {})
    ordered = await _ordered_fixture_titles(client, user_auth_headers, url=url, expect=set(expected), **params)
    assert ordered == expected


@pytest.mark.parametrize(("url", "params", "expect"), [
    # Your mean: Six 6, Mixed 7 (9 and 5), Eight 8, so your top is 34% / 67% / 100%.
    (ANIME_SEARCH_URL, {"your_score_min": 7}, {"Yr Mixed", "Yr Eight"}),
    (ANIME_SEARCH_URL, {"your_score_max": 7}, {"Yr Six", "Yr Mixed"}),
    (ANIME_SEARCH_URL, {"your_top_percent": 34}, {"Yr Eight"}),
    (ANIME_SEARCH_URL, {"your_top_percent": 67}, {"Yr Mixed", "Yr Eight"}),
    (ANIME_SEARCH_URL, {"your_score_min": 6.5, "your_top_percent": 50}, {"Yr Eight"}),
    # Your own ratings: Mixed 9, Eight 8, Six 6, Mixed 2 5, so 25% / 50% / 75% / 100%.
    (MEDIA_SEARCH_URL, {"your_score_min": 8}, {"Yr Mixed", "Yr Eight"}),
    (MEDIA_SEARCH_URL, {"your_score_max": 6}, {"Yr Six", "Yr Mixed 2"}),
    (MEDIA_SEARCH_URL, {"your_top_percent": 50}, {"Yr Mixed", "Yr Eight"}),
], ids=[
    "anime_min", "anime_max", "anime_top34", "anime_top67", "anime_min_and_top",
    "media_min", "media_max", "media_top50",
])
async def test_your_score_filters_read_what_your_rating_shows(
    client, user_auth_headers, admin_auth_headers, db_session, url, params, expect,
):
    """The anime grain filters by the mean the Your rating sort shows, the media grain by
    the media's own rating; the top N% ranks among the caller's rated rows as the "Top N%"
    badge ranks. Unrated rows never pass, Yr Unrated although the admin rated it 10, and
    Mixed's 9 alone would put it in the anime grain's top 34%."""
    await _rate_yours(client, user_auth_headers, admin_auth_headers, db_session)
    await _ordered_fixture_titles(client, user_auth_headers, url=url, expect=expect, **params)


@pytest.mark.parametrize("params", [
    {"rated": ["in_progress"]}, {"watchlisted": True}, {"sort": "your_rating"},
    {"query": "greenhouse", "search_type": "rating_notes"}, {"your_score_min": 0}, {"your_top_percent": 100},
], ids=["rated", "watchlisted", "your_rating", "notes", "your_score", "your_top"])
async def test_personal_filters_and_sort_do_not_rescope_the_aggregates(
    client, user_auth_headers, db_session, params,
):
    """The caller rated, noted and listed only the side story (weight 0) of an anime
    whose main story scores 8.0. Narrowing the grouped rows to those media would leave
    the anime unscored, and `score_min` — a HAVING over Phase A's aggregates, which the
    card's refetch never sees — would drop it."""
    await _make_anime(db_session, mal_id=87831, title="Rsc Scoped", media=[
        {"title": "Rsc Scoped", "score": 8.0, "scored_by": 1000},
        {"title": "Rsc Scoped OVA", "relation_type": RelationType.SideStory, "score": 5.0, "scored_by": 1000},
    ])
    side = (await _media_uuids(db_session, ["Rsc Scoped OVA"]))["Rsc Scoped OVA"]
    await rate_media(client, user_auth_headers, side, _DONE, note="The greenhouse special was charming.")
    await list_media(client, user_auth_headers, side)
    await _ordered_fixture_titles(
        client, user_auth_headers, url=ANIME_SEARCH_URL, expect={"Rsc Scoped"}, score_min=7, **params,
    )


def _announced(name: SeasonType, year: int) -> dict:
    return {**_season(name, year), **_UNAIRED}


# Inserted latest announcement first; Dropped and Unrated announce earliest, so either
# would lead if it slipped in, and Finished is all done but announces nothing.
_ANC_FIXTURE = {
    "Anc Later": [("Anc Later", {}, _DONE), ("Anc Later 2", _announced(SeasonType.Fall, 2031), None)],
    "Anc Hold": [("Anc Hold", {}, _HOLD), ("Anc Hold 2", _announced(SeasonType.Spring, 2031), None)],
    "Anc Main": [
        ("Anc Main", {}, _DONE), ("Anc Main OVA", _SIDE, None),
        ("Anc Main 2", _announced(SeasonType.Summer, 2030), None),
    ],
    "Anc Progress": [
        ("Anc Progress", {}, _DONE), ("Anc Progress 2", {}, None),
        ("Anc Progress 3", _announced(SeasonType.Winter, 2030), None),
    ],
    "Anc Dropped": [("Anc Dropped", {}, _DROP), ("Anc Dropped 2", _announced(SeasonType.Winter, 2029), None)],
    "Anc Unrated": [("Anc Unrated", {}, None), ("Anc Unrated 2", _announced(SeasonType.Winter, 2029), None)],
    # Sequels and nothing announced: what the rows' Not yet aired keeps out.
    "Anc Finished": [("Anc Finished", {}, _DONE), ("Anc Finished 2", {}, _DONE)],
}
# The row's own params, so the test follows the seeder.
_CONTINUATIONS_QUERY = {
    **next(c.params for c in CAROUSELS if c.key == "announced-continuations"), "limit": 25,
}


async def test_announced_continuations_carousel(
    client, user_auth_headers, restricted_user_auth_headers, db_session,
):
    """The anime you have rated, short of dropping them, with a main story announced —
    the next season first."""
    await _make_rated(db_session, client, user_auth_headers, _ANC_FIXTURE, mal_id=87841)
    expected = ["Anc Progress", "Anc Main", "Anc Hold", "Anc Later"]
    ordered = await _ordered_fixture_titles(
        client, user_auth_headers, url=ANIME_SEARCH_URL, expect=set(expected), **_CONTINUATIONS_QUERY,
    )
    assert ordered == expected

    resp = await client.get(ANIME_SEARCH_URL, params=_CONTINUATIONS_QUERY, headers=restricted_user_auth_headers)
    assert resp.status_code == 403, resp.text


@pytest.mark.parametrize("params", [{"watchlisted": True}, {"rated": ["none"]}], ids=["watchlisted", "unrated"])
async def test_media_personal_filters_stay_inside_the_spoiler_frontier(
    client, user_auth_headers, db_session, params,
):
    """In hide mode, rating Spf 1 reveals it and the next main, Spf 2; Spf 3 lies beyond
    the frontier. Listed and unrated, Spf 3 still stays hidden: the personal filters
    narrow the visible set, never replace it."""
    await _make_anime(db_session, mal_id=87851, title="Spf", media=[{"title": f"Spf {n}"} for n in (1, 2, 3)])
    uuids = await _media_uuids(db_session, ["Spf 1", "Spf 2", "Spf 3"])
    await rate_media(client, user_auth_headers, uuids["Spf 1"], _DONE)
    await list_media(client, user_auth_headers, uuids["Spf 2"], uuids["Spf 3"])
    resp = await client.put("/users/settings", json={"spoiler_level": "hide"}, headers=user_auth_headers)
    assert resp.status_code == 200, resp.text
    await _ordered_fixture_titles(client, user_auth_headers, url=MEDIA_SEARCH_URL, expect={"Spf 2"}, **params)


# ---------------------------------------------------------------------------
# Unit test for the LIKE-escape helper — wildcards in user queries must
# match literally, not as SQL wildcards.
# ---------------------------------------------------------------------------

def test_escape_like_neutralises_wildcards():
    assert _escape_like("100%") == "100\\%"
    assert _escape_like("a_b") == "a\\_b"
    assert _escape_like("path\\name") == "path\\\\name"
    assert _escape_like("plain text") == "plain text"


def test_escape_like_handles_combined_wildcards():
    assert _escape_like("50%_off\\sale") == "50\\%\\_off\\\\sale"


# ---------------------------------------------------------------------------
# For you: the caller's stored ranking as a sort, a filter and its reasons
# ---------------------------------------------------------------------------

# First's two media score 6 then 9, so the weighted tiebreak would put its sequel first;
# Unranked scores best of all and still comes last, its media top-rated first — the sort's
# own tiebreak — where watching order would lead with its first season.
_FOR_YOU = {
    "Fy Second": [("Fy Second", {"score": 8.0})],
    "Fy First": [("Fy First", {"score": 6.0}), ("Fy First S2", {"score": 9.0})],
    "Fy Unranked": [("Fy Unranked", {"score": 7.5}), ("Fy Unranked S2", {"score": 9.5})],
    "Fy Third": [("Fy Third", {"score": 7.0})],
}


@pytest.fixture
async def ranked(db_session, user_auth_headers, monkeypatch):
    """`_FOR_YOU` with the caller's ranking stored as First, Second, Third — Unranked left
    out, Third in the hot tier — and the recompute stubbed so the stored rows stand. The
    admin's ranking runs the other way and holds Unranked, so a search reading anyone's but the
    caller's shows. Second's lines name Third, a galaxy sector and region by id, Third's the
    caller's list."""
    async def keep(*args, **kwargs):
        return None
    monkeypatch.setattr(recommender_service, "ensure_fresh", keep)
    await _make_franchises(db_session, {
        anime: [(title, {**columns, "scored_by": 100_000}) for title, columns in media] for anime, media in _FOR_YOU.items()
    }, mal_id=87901)
    user_id = (await UserDAO().get_by_username(db_session, "normaluser")).id
    ids = dict((await db_session.execute(select(Anime.title, Anime.id).where(Anime.title.like("Fy %")))).tuples().all())
    fit = GalaxyFit(models=b"", params={})
    tag = Tag(user_id=user_id, name="Fy list")
    db_session.add_all([fit, tag])
    await db_session.flush()
    sector = GalaxyGroup(fit_id=fit.id, number=0, auto_name="Fy sector", x=0.0, y=0.0)
    region = GalaxyGroup(fit_id=fit.id, number=1, name="Fy region", auto_name="Fy unnamed", x=0.0, y=0.0)
    db_session.add_all([sector, region])
    await db_session.flush()
    recommended = {"verdict": RecommendationVerdict.RECOMMENDED, "held": False}
    db_session.add_all([
        Recommendation(
            user_id=user_id, anime_id=ids["Fy First"], rank=1, **recommended,
            lines=[{"concept": "continuation", "multiplier": 3.0, "timing": None, "continues": True}],
        ),
        Recommendation(
            user_id=user_id, anime_id=ids["Fy Second"], rank=2, **recommended,
            lines=[
                {"concept": "favourite", "multiplier": 1.3, "timing": None, "anime_id": ids["Fy Third"]},
                {"concept": "galaxy", "multiplier": 2.0, "timing": None, "sector_id": sector.id, "region_id": region.id},
            ],
        ),
        Recommendation(
            user_id=user_id, anime_id=ids["Fy Third"], rank=3, verdict=RecommendationVerdict.RECOMMENDED, held=True,
            hot=[HotReason.AIRING, HotReason.SOON],
            lines=[{"concept": "watchlist", "multiplier": 20.0, "timing": None, "priority": 1, "list_id": tag.id, "listed_ago": 2}],
        ),
    ])
    admin_id = (await UserDAO().get_by_username(db_session, settings.ADMIN_USERNAME)).id
    db_session.add_all(
        Recommendation(user_id=admin_id, anime_id=ids[title], rank=rank, **recommended, lines=[])
        for rank, title in enumerate(["Fy Unranked", "Fy Third", "Fy Second", "Fy First"], start=1)
    )
    await db_session.flush()
    return ids


@pytest.mark.parametrize(("url", "ranked_order"), [
    (ANIME_SEARCH_URL, ["Fy First", "Fy Second", "Fy Third"]),
    (MEDIA_SEARCH_URL, ["Fy First", "Fy First S2", "Fy Second", "Fy Third"]),
], ids=["anime", "media"])
async def test_for_you_follows_the_stored_ranking(client, user_auth_headers, ranked, url, ranked_order):
    """Rank order whatever direction a link asks for (docs/features/search.md#sorting),
    unranked last; at the media grain one anime's media keep their watching order within its
    place."""
    expected = [*ranked_order, *(["Fy Unranked S2", "Fy Unranked"] if url == MEDIA_SEARCH_URL else ["Fy Unranked"])]
    for direction in ({}, {"sort_dir": "desc"}):
        ordered = await _ordered_fixture_titles(
            client, user_auth_headers, url=url, expect=set(expected), sort="for_you", **direction,
        )
        assert ordered == expected, direction


async def test_the_map_ranks_by_the_stored_ranking(client, user_auth_headers, ranked, db_session):
    """`/search/anime/ranks` under `for_you`, the galaxy's For you colouring: rank 1 best,
    the way the ranking ascends, and an anime with no rank left out rather than last."""
    res = await client.get("/search/anime/ranks", params={"sort": "for_you"}, headers=user_auth_headers)
    assert res.status_code == 200, res.text
    rows = await db_session.execute(select(Anime.uuid, Anime.title).where(Anime.id.in_(ranked.values())))
    top = {title: res.json().get(str(uuid)) for uuid, title in rows.tuples()}
    assert top["Fy Unranked"] is None
    assert top["Fy First"] < top["Fy Second"] < top["Fy Third"]


@_BOTH_VIEWS
async def test_for_you_rows_carry_their_reasons(client, user_auth_headers, ranked, db_session, url):
    """The verdict, tier and lines, with the ids a line holds read into names: the
    favourite's uuid and title, a group's own name else its generated one, the list's current
    name. An anime the ranking does not hold carries none; a media carries its anime's."""
    await db_session.execute(update(Tag).where(Tag.name == "Fy list").values(name="Fy renamed"))
    rows = await _fixture_rows(
        client, user_auth_headers, url=url, sort="for_you",
        expect={"Fy First", "Fy Second", "Fy Third", "Fy Unranked"}
        | ({"Fy First S2", "Fy Unranked S2"} if url == MEDIA_SEARCH_URL else set()),
    )
    rec = {row["title"]: row["recommendation"] for row in rows}
    assert rec["Fy Unranked"] is None
    assert (rec["Fy First"]["verdict"], rec["Fy First"]["held"], rec["Fy First"]["hot"]) == ("recommended", False, [])
    assert rec["Fy First"]["lines"][0]["continues"] is True
    favourite, galaxy = rec["Fy Second"]["lines"]
    third = await db_session.scalar(select(Anime.uuid).where(Anime.id == ranked["Fy Third"]))
    assert (favourite["anime"], favourite["title"]) == (str(third), "Fy Third")
    assert (galaxy["sector"], galaxy["region"]) == ("Fy sector", "Fy region")
    assert (rec["Fy Third"]["held"], rec["Fy Third"]["hot"]) == (True, ["airing", "soon"])
    assert rec["Fy Third"]["lines"][0] | {"multiplier": None} == {
        "concept": "watchlist", "family": "list", "multiplier": None, "timing": None, "priority": 1,
        "list_name": "Fy renamed", "listed_ago": 2,
    }
    if url == MEDIA_SEARCH_URL:
        assert rec["Fy First S2"] == rec["Fy First"]


@pytest.mark.parametrize(("url", "held", "rest"), [
    (ANIME_SEARCH_URL, {"Fy First", "Fy Second"}, {"Fy Third", "Fy Unranked"}),
    (MEDIA_SEARCH_URL, {"Fy First", "Fy First S2", "Fy Second"}, {"Fy Third", "Fy Unranked", "Fy Unranked S2"}),
], ids=["anime", "media"])
async def test_recommended_keeps_the_recommended_outside_the_hot_tier(client, user_auth_headers, ranked, url, held, rest):
    """Third is Recommended too, but in the hot tier, so the filter leaves it out."""
    await _fixture_rows(client, user_auth_headers, url=url, expect=held, recommended=True)
    await _fixture_rows(client, user_auth_headers, url=url, expect=rest, recommended=False)


@pytest.fixture
def fresh_calls(monkeypatch):
    """`ensure_fresh` stubbed: what each call asked to expose."""
    calls = []

    async def spy(db, user_id, *, expose):
        calls.append(expose)
    monkeypatch.setattr(recommender_service, "ensure_fresh", spy)
    return calls


@_BOTH_VIEWS
@pytest.mark.parametrize(("params", "refreshes"), [
    ({}, False), ({"sort": "your_rating"}, False), ({"sort": "for_you"}, True), ({"recommended": True}, True),
], ids=["plain", "your_rating", "for_you", "recommended"])
async def test_only_a_search_reading_the_ranking_refreshes_it(client, user_auth_headers, fresh_calls, url, params, refreshes):
    resp = await client.get(url, params={"anime_season": _RANK_SEASON.filter, **params}, headers=user_auth_headers)
    assert resp.status_code == 200, resp.text
    assert bool(fresh_calls) is refreshes


@pytest.mark.parametrize(("url", "params", "exposes"), [
    (ANIME_SEARCH_URL, {}, True),
    (ANIME_SEARCH_URL, {"query": "Fy"}, False),
    (ANIME_SEARCH_URL, {"recommended": False}, False),
    (ANIME_SEARCH_URL, {"top_percent": 5}, False),
    (ANIME_SEARCH_URL, {"sort": "top_rated"}, False),
    (MEDIA_SEARCH_URL, {}, False),
    ("/search/anime/uuids", {}, False),
], ids=["row", "query", "not-recommended", "narrowed", "re-sorted", "media", "uuids"])
async def test_only_the_rows_own_search_logs_it_as_seen(client, user_auth_headers, fresh_calls, url, params, exposes):
    """Each search here reads the ranking, so each refreshes it; only the Home row's own, the
    carousel's params and nothing else, shows the row, so only it logs the row as seen. The params
    are read off the carousel itself, not `recommender_service._ROW`, so a `_ROW` naming the wrong
    carousel fails here."""
    row = next(c for c in CAROUSELS if c.key == "recommended").params
    resp = await client.get(url, params={**row, **params}, headers=user_auth_headers)
    assert resp.status_code == 200, resp.text
    assert fresh_calls == [exposes]
