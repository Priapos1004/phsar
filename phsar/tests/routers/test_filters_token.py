import pytest

from app.core.config import settings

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

TOO_MANY_ELEMENTS_FILTER_PAYLOAD = {
    "query": "spy",
    "studio_name": ["Bones", "MAPPA", "Madhouse", "Sunrise", "Trigger", "Wit", "Shaft", "Kyoto"],
    "anime_season": ["Winter 2022"],
    "media_type": ["TV"]
}

@pytest.mark.asyncio
async def test_create_token_too_long(client, admin_auth_headers, monkeypatch):
    monkeypatch.setattr(settings, "MAX_TOKEN_LENGTH", 50)
    response = await client.post(
        "/filters/create-token",
        json=VALID_FILTER_PAYLOAD,
        headers=admin_auth_headers
    )
    assert response.status_code == 400, f"Expected 400 for long token, got {response.status_code}"
    assert "token is too long" in response.text.lower()

async def test_create_token_too_many_items(client, admin_auth_headers):
    response = await client.post(
        "/filters/create-token", json=TOO_MANY_ELEMENTS_FILTER_PAYLOAD, headers=admin_auth_headers,
    )
    assert response.status_code == 422
    assert "studio_name takes at most" in response.json()["detail"][0]["msg"]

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
    """A link without a filter that came later still opens, and searches as it did."""
    data = await _round_trip(client, user_auth_headers, VALID_FILTER_PAYLOAD)
    assert {key: data[key] for key in OPTIONAL_FILTERS} == {
        "top_percent": None, "studio_mode": "any", "airing_scope": "all", "with_sequels": None,
        "rated": None, "watchlisted": None, "sort": None, "sort_dir": None,
    }


async def test_token_rejects_a_genre_list_over_the_cap(client, user_auth_headers):
    genres = {"groups": [{"include": ["Action", "Comedy", "Drama", "Fantasy", "Horror", "Mystery"]}]}
    resp = await client.post(
        "/filters/create-token", json={**VALID_FILTER_PAYLOAD, "genres": genres}, headers=user_auth_headers,
    )
    assert resp.status_code == 422


async def test_token_rejects_genre_text_that_is_no_unicode(client, user_auth_headers):
    """The genres as text, which only the query is meant to send, in a body that can hold a lone
    surrogate."""
    resp = await client.post(
        "/filters/create-token", content=b'{"genres": "\\ud800"}',
        headers={**user_auth_headers, "Content-Type": "application/json"},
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


async def test_a_token_that_cannot_be_read_is_a_400(client, user_auth_headers):
    """What counts as unreadable is `test_token_service.py`'s."""
    resp = await client.get("/filters/verify-token", params={"token": "not-a-token"}, headers=user_auth_headers)
    assert resp.status_code == 400
    assert "search again" in resp.text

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

    # Missing auth for verify
    verify_resp = await client.get("/filters/verify-token", params={"token": "x"})
    assert verify_resp.status_code == 401, f"Verify without auth: Expected 401, got {verify_resp.status_code}"
