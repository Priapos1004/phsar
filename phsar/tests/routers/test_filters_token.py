import logging

import pytest

from app.core.config import settings
from app.core.security import create_token, create_url_token

logger = logging.getLogger(__name__)

VALID_FILTER_PAYLOAD = {
    "query": "spy",
    "genres": {"groups": [{"include": ["Action", "Comedy"]}]},
    "anime_season": ["Winter 2022"],
    "media_type": ["TV"]
}

# Optional, so a token minted without them verifies to their defaults.
OPTIONAL_FILTERS = {
    "top_percent": 20, "studio_mode": "all", "airing_scope": "main", "with_sequels": True,
    "rated": ["in_progress", "main"], "watchlisted": False, "sort": "your_rating", "sort_dir": "asc",
}

TOO_LONG_FILTER_PAYLOAD = {
    "query": (
        "In this anime, a group of genetically enhanced teenagers engage in a philosophical battle against "
        "a corrupt government while navigating themes of identity, memory and free will."
    ),
    "genres": {"groups": [{"include": [
        "Magical Sex Shift",
        "High Stakes Game",
        "Love Status Quo",
        "Performing Arts",
        "Adult Cast"]}]},
    "anime_season": [
        "Winter 2022",
        "Spring 2022",
        "Summer 2022",
        "Summer 2021",
        "Winter 2023"],
    "media_type": ["TV", "Movie", "OVA", "ONA", "TVSpecial"],
    "relation_type": ["main", "summary", "alternative_version", "side_story"],
    "age_rating": [
        "G - All Ages",
        "PG - Children",
        "PG-13 - Teens 13 or older",
        "R - 17+ (violence & profanity)",
        "R+ - Mild Nudity"
    ],
    "airing_status": ["Currently Airing", "Finished Airing", "Not Yet Aired"],
    "studio_name": [
        "Studio A with a pretty long name that keeps going well past what any real studio would call itself",
        "Studio B also having the longest name ever seen, until Studio A came along and outdid it",
        "Studio C having a name that could reach the atmosphere and then carry on into orbit and beyond",
        "Studio D with a name that is just too long to be real",
        "Studio E going on and on with its name for no reason at all really no reason at all"
    ],
    "score_min": 0,
    "score_max": 10,
    "scored_by_min": 1000,
    "episodes_min": 1,
    "episodes_max": 100,
    "duration_per_episode_min": 10,
    "duration_per_episode_max": 60,
    "total_watch_time_min": 100,
    "total_watch_time_max": 10000
}

TOO_MANY_ELEMENTS_FILTER_PAYLOAD = {
    "query": "spy",
    "studio_name": ["Bones", "MAPPA", "Madhouse", "Sunrise", "Trigger", "Wit", "Shaft", "Kyoto"],
    "anime_season": ["Winter 2022"],
    "media_type": ["TV"]
}

@pytest.mark.asyncio
async def test_create_token_too_long(client, admin_auth_headers):
    response = await client.post(
        "/filters/create-token",
        json=TOO_LONG_FILTER_PAYLOAD,
        headers=admin_auth_headers
    )
    assert response.status_code == 400, f"Expected 400 for long token, got {response.status_code}"
    logger.debug(f"Create token with too long token response: {response.json()}")
    assert "token is too long" in response.text.lower()

@pytest.mark.asyncio
async def test_create_token_too_many_items(client, admin_auth_headers):
    response = await client.post(
        "/filters/create-token",
        json=TOO_MANY_ELEMENTS_FILTER_PAYLOAD,
        headers=admin_auth_headers
    )
    assert response.status_code == 400, f"Expected 400 for too many filter items, got {response.status_code}"
    logger.debug(f"Create token with too many items response: {response.json()}")
    assert "exceeds maximum allowed items" in response.text.lower()

@pytest.mark.asyncio
async def test_verify_token_missing_search_data(client, admin_auth_headers):
    # Create a valid token with missing 'data' field manually
    bad_payload = {
        "ver": settings.CURRENT_SEARCH_API_VERSION,
        # intentionally no 'data' field
    }
    bad_token = create_token(bad_payload, settings.SEARCH_SECRET_KEY)

    response = await client.get(
        "/filters/verify-token",
        params={"token": bad_token},
        headers=admin_auth_headers
    )
    assert response.status_code == 400, f"Expected 400 for missing search data, got {response.status_code}"
    logger.debug(f"Verify token without search data response: {response.json()}")
    assert "missing search data" in response.text.lower()

async def test_verify_token_without_version_reads_as_malformed(client, admin_auth_headers):
    # Signed with the real key, so only the ver requirement rejects it.
    bad_token = create_token({}, settings.SEARCH_SECRET_KEY)

    response = await client.get(
        "/filters/verify-token",
        params={"token": bad_token},
        headers=admin_auth_headers
    )
    assert response.status_code == 400
    assert "malformed" in response.text.lower()

@pytest.mark.asyncio
async def test_create_and_verify_token_as_admin(client, admin_auth_headers):
    # Create token
    create_resp = await client.post(
        "/filters/create-token",
        json=VALID_FILTER_PAYLOAD,
        headers=admin_auth_headers
    )
    assert create_resp.status_code == 200, f"Admin create: Expected 200, got {create_resp.status_code}"

    token_data = create_resp.json()
    assert "token" in token_data
    token = token_data["token"]
    assert isinstance(token, str)

    # Verify token
    verify_resp = await client.get(
        "/filters/verify-token",
        params={"token": token},
        headers=admin_auth_headers
    )
    assert verify_resp.status_code == 200, f"Admin verify: Expected 200, got {verify_resp.status_code}"
    data = verify_resp.json()
    assert data["query"] == "spy"
    assert "Action" in data["genres"]["groups"][0]["include"]


async def _round_trip(client, headers, payload: dict) -> dict:
    create_resp = await client.post("/filters/create-token", json=payload, headers=headers)
    assert create_resp.status_code == 200, create_resp.text
    verify_resp = await client.get(
        "/filters/verify-token", params={"token": create_resp.json()["token"]}, headers=headers,
    )
    assert verify_resp.status_code == 200, verify_resp.text
    return verify_resp.json()


async def test_token_carries_the_optional_filters(client, user_auth_headers):
    data = await _round_trip(client, user_auth_headers, {**VALID_FILTER_PAYLOAD, **OPTIONAL_FILTERS})
    assert {key: data[key] for key in OPTIONAL_FILTERS} == OPTIONAL_FILTERS


async def test_token_without_the_optional_filters_reads_their_defaults(client, user_auth_headers):
    """An earlier link still opens, and searches as it did."""
    data = await _round_trip(client, user_auth_headers, VALID_FILTER_PAYLOAD)
    assert {key: data[key] for key in OPTIONAL_FILTERS} == {
        "top_percent": None, "studio_mode": "any", "airing_scope": "all", "with_sequels": None,
        "rated": None, "watchlisted": None, "sort": None, "sort_dir": None,
    }


@pytest.mark.parametrize(("legacy", "genres"), [
    ({"genre_name": ["Action", "Comedy"], "genre_mode": "any"},
     {"mode": "any", "groups": [{"mode": "any", "include": ["Action", "Comedy"], "exclude_mode": "any", "exclude": []}]}),
    ({"genre_name": ["Action"]},
     {"mode": "any", "groups": [{"mode": "all", "include": ["Action"], "exclude_mode": "any", "exclude": []}]}),
    ({"genre_mode": "any"}, None),
], ids=["names_and_mode", "names_alone", "mode_alone"])
async def test_a_flat_genre_token_reads_as_one_group(client, user_auth_headers, legacy, genres):
    """A link carrying the flat genre pair still filters by its genres, not by none."""
    token = create_url_token({"query": "spy", **legacy})
    resp = await client.get("/filters/verify-token", params={"token": token}, headers=user_auth_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["genres"] == genres
    assert "genre_name" not in data and "genre_mode" not in data


@pytest.mark.parametrize(("legacy", "read"), [
    ({"upcoming_main": True, "airing_status": ["Finished Airing"]},
     {"with_sequels": True, "airing_status": ["Not yet aired"], "airing_scope": "main"}),
    ({"upcoming_main": False, "airing_status": ["Finished Airing"]},
     {"with_sequels": None, "airing_status": ["Finished Airing"], "airing_scope": "all"}),
], ids=["on", "off"])
async def test_an_upcoming_main_token_reads_as_the_continuations(client, user_auth_headers, legacy, read):
    """A link carrying the retired param still keeps the continuations, widened past the
    statuses it carries, rather than dropping the filter without a word."""
    token = create_url_token({"query": "spy", **legacy})
    resp = await client.get("/filters/verify-token", params={"token": token}, headers=user_auth_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert {key: data[key] for key in read} == read
    assert "upcoming_main" not in data


async def test_token_rejects_a_genre_list_over_the_cap(client, user_auth_headers):
    genres = {"groups": [{"include": ["Action", "Comedy", "Drama", "Fantasy", "Horror", "Mystery"]}]}
    resp = await client.post(
        "/filters/create-token", json={**VALID_FILTER_PAYLOAD, "genres": genres}, headers=user_auth_headers,
    )
    assert resp.status_code == 422


@pytest.mark.parametrize("top_percent", [0, 101])
async def test_token_rejects_a_top_percent_out_of_range(client, user_auth_headers, top_percent):
    resp = await client.post(
        "/filters/create-token", json={**VALID_FILTER_PAYLOAD, "top_percent": top_percent}, headers=user_auth_headers,
    )
    assert resp.status_code == 422


async def test_token_carries_the_stripped_query(client, user_auth_headers):
    data = await _round_trip(client, user_auth_headers, {**VALID_FILTER_PAYLOAD, "query": "  spy  "})
    assert data["query"] == "spy"


async def test_token_that_no_longer_validates_reads_as_malformed(client, user_auth_headers):
    """An earlier link over today's query cap: a 400, not a 500."""
    token = create_url_token({**VALID_FILTER_PAYLOAD, "query": "x" * 201})
    resp = await client.get("/filters/verify-token", params={"token": token}, headers=user_auth_headers)
    assert resp.status_code == 400
    assert "malformed" in resp.text.lower()

@pytest.mark.asyncio
async def test_token_endpoints_as_user(client, user_auth_headers):
    create_resp = await client.post(
        "/filters/create-token",
        json=VALID_FILTER_PAYLOAD,
        headers=user_auth_headers
    )
    assert create_resp.status_code == 200, f"User create: Expected 200, got {create_resp.status_code}"
    token = create_resp.json()["token"]

    verify_resp = await client.get(
        "/filters/verify-token",
        params={"token": token},
        headers=user_auth_headers
    )
    assert verify_resp.status_code == 200, f"User verify: Expected 200, got {verify_resp.status_code}"

@pytest.mark.asyncio
async def test_token_endpoints_as_restricted_user(client, restricted_user_auth_headers):
    create_resp = await client.post(
        "/filters/create-token",
        json=VALID_FILTER_PAYLOAD,
        headers=restricted_user_auth_headers
    )
    assert create_resp.status_code == 200, f"Restricted create: Expected 200, got {create_resp.status_code}"
    token = create_resp.json()["token"]

    verify_resp = await client.get(
        "/filters/verify-token",
        params={"token": token},
        headers=restricted_user_auth_headers
    )
    assert verify_resp.status_code == 200, f"Restricted verify: Expected 200, got {verify_resp.status_code}"

@pytest.mark.asyncio
async def test_token_endpoints_without_token(client):
    # Missing auth for create
    create_resp = await client.post("/filters/create-token", json=VALID_FILTER_PAYLOAD)
    assert create_resp.status_code == 401, f"Create without auth: Expected 401, got {create_resp.status_code}"

    # Invalid token
    fake_token = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.invalid.payload"
    verify_resp = await client.get("/filters/verify-token", params={"token": fake_token})
    assert verify_resp.status_code == 401, f"Verify invalid token: Expected 401, got {verify_resp.status_code}"
