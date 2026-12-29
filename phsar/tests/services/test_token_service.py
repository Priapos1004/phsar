"""The search token (`token_service`). Anyone can write one, so most of these are about reading
a token the app never made."""

import base64
import json
import zlib

import pytest

from app.core.config import settings
from app.exceptions import MalformedTokenError
from app.schemas.media_filter_schema import (
    MAX_GENRE_GROUPS,
    ExtendedMediaSearchFilters,
)
from app.services.token_service import (
    MAX_UNPACKED_BYTES,
    generate_search_token,
    read_search_token,
)
from tests._helpers import OUT_OF_BOUNDS_FILTERS

pytestmark = pytest.mark.nodb


def _pack(raw: bytes) -> str:
    """Any bytes as a token."""
    return base64.urlsafe_b64encode(zlib.compress(raw)).rstrip(b"=").decode()


def _token(filters: object, ver: str = settings.CURRENT_SEARCH_API_VERSION) -> str:
    return _pack(json.dumps({"ver": ver, "filters": filters}).encode())


def test_the_filters_come_back_as_they_went_in():
    filters = ExtendedMediaSearchFilters(
        query="鬼滅の刃", genres={"groups": [{"include": ["Action"], "exclude": ["Drama"]}]}, studio_name=["ufotable"],
        anime_season=["Fall 2026"], score_min=7.5, episodes_max=26, media_type=["TV"], sort="your_rating",
    )
    read = read_search_token(generate_search_token(filters).token)
    assert read == filters
    assert read.model_fields_set == filters.model_fields_set


def test_the_largest_filters_come_back():
    """The free-text filters at their limits, in the character JSON writes longest: the rest add little."""
    name = "\x01" * 200
    names = [name] * settings.MAX_ITEMS
    filters = ExtendedMediaSearchFilters(
        query=name, studio_name=names, airing_status=names,
        genres={"groups": [{"include": names, "exclude": names}] * MAX_GENRE_GROUPS},
    )
    assert read_search_token(generate_search_token(filters).token) == filters


def test_a_chat_app_links_the_whole_token():
    for n in range(200):
        filters = ExtendedMediaSearchFilters(query="a" * n)
        token = generate_search_token(filters).token
        # Only a base64 length divisible by 4 can end in "-" or "_".
        assert len(token) % 4
        assert "." not in token
        assert read_search_token(token) == filters


@pytest.mark.parametrize("token", [
    "", "not-a-token", "é",
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJ2ZXIiOiJ2MS4xLjAiLCJkYXRhIjoiIn0.c2lnbmF0dXJl",
    _token({"query": "spy"})[:-4],
    _pack(b"[" * (MAX_UNPACKED_BYTES - 1)),
    _pack(b"\xff"),
    _pack(b"[]"),
    _pack(b'{"filters": {}}'),
    _pack(json.dumps({"ver": settings.CURRENT_SEARCH_API_VERSION}).encode()),
    _token(["query"]),
    _token({}, ver="v0"),
], ids=[
    "empty", "not_base64", "not_ascii", "jwt", "cut_short", "deep_json", "not_unicode",
    "a_list", "no_version", "no_filters", "filters_not_an_object", "another_version",
])
def test_a_broken_token_reads_as_malformed(token):
    with pytest.raises(MalformedTokenError):
        read_search_token(token)


def test_a_zip_bomb_is_refused():
    """An unknown filter is ignored, so only the size is wrong."""
    token = _token({"padding": " " * 500_000})
    assert len(token) <= settings.MAX_TOKEN_LENGTH
    with pytest.raises(MalformedTokenError):
        read_search_token(token)


def test_a_token_longer_than_the_app_makes_is_refused():
    """What follows the compressed stream is ignored, so only the length is wrong."""
    token = _token({"query": "spy"})
    token += "A" * (settings.MAX_TOKEN_LENGTH - len(token))
    assert read_search_token(token).query == "spy"
    with pytest.raises(MalformedTokenError):
        read_search_token(token + "AAAA")


@pytest.mark.parametrize(("param", "value"), [
    *OUT_OF_BOUNDS_FILTERS, ("query", "a\0b"), ("query", "\ud800"), ("query", "x" * 201),
    ("genres", {"groups": [{"include": ["a\0b"]}]}), ("studio_name", ["Bones"] * (settings.MAX_ITEMS + 1)),
], ids=lambda value: ascii(value)[:40])
def test_a_filter_the_app_would_not_write_reads_as_malformed(param, value):
    with pytest.raises(MalformedTokenError):
        read_search_token(_token({param: value}))
