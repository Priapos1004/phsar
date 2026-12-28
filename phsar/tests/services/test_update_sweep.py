"""update_sweep dispatcher + tier query tests.

Diff and refresh-one-anime tests use the rolled-back db_session fixture.
Full-dispatcher tests can't — `update_sweep_dispatcher` calls
session.commit() per anime, which ends the connection-bound outer
transaction the fixture relies on. Those tests open their own sessions
via async_session_maker and clean up the inserted rows explicitly,
mirroring tests/services/test_job_worker.py.

Diff/dispatcher tests inject a fake scraper whose extract_information is
the identity (returns the preshaped payload as-is) so each test cooks
the exact payload it wants without rebuilding a full MAL response.
"""

import json
import logging
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.db import async_session_maker
from app.daos.anime_dao import AnimeDAO
from app.exceptions import MalIdNotFoundError, TransientUpstreamError
from app.models.anime import Anime
from app.models.anime_freshness import AnimeFreshness
from app.models.delete_candidate import DeleteCandidate, DeleteCandidateStatus
from app.models.genre import Genre, GenreType
from app.models.media import Media, MediaType, SeasonType
from app.models.media_freshness import MediaFreshness
from app.models.media_genre import MediaGenre
from app.models.media_relation_edges import MediaRelationEdges
from app.models.media_studio import MediaStudio
from app.models.media_unwanted import MediaUnwanted
from app.models.studio import Studio
from app.services import galaxy_service
from app.services.delete_candidate_service import raise_sweep_404_candidate
from app.services.scrape_dispatcher import (
    HentaiRemoval,
    _advance_anime_freshness,
    _advance_media_freshness,
    _apply_genre_diff,
    _apply_media_diff,
    _apply_metadata_diff,
    _apply_studio_diff,
    _qualifies_for_relations_probe,
    _refresh_one_anime,
    update_sweep_dispatcher,
)
from tests._database import migration_module
from tests._helpers import NoopProgressReporter, fake_job, media_kwargs


class _FakeScraper:
    """Stand-in for MalScraper in dispatcher tests.

    `extract_information` is the identity so tests cook payloads directly.
    `search_title` is implemented as a recorder that vends canned
    `(relations_list, all_info, unwanted_media)` tuples per seed."""

    def __init__(
        self,
        payloads_by_mal_id: dict[int, dict],
        error_for_mal_id: int | None = None,
        search_title_returns: dict[int, tuple] | None = None,
        search_title_error_for_seed: int | None = None,
        error_for_all: BaseException | None = None,
        error_504_for_mal_ids: set[int] | None = None,
        error_404_for_mal_ids: set[int] | None = None,
    ):
        self._payloads = payloads_by_mal_id
        self._error_for = error_for_mal_id
        # When set, EVERY refresh_anime call raises this — models a total MAL
        # outage (every media 504s), the scenario the sweep circuit breaker
        # aborts on.
        self._error_for_all = error_for_all
        # A subset of media that 504 while the rest refresh cleanly — models a
        # partial outage (some anime committed, then MAL goes down), so a test
        # can assert the breaker still carries the gathered stats. The 504
        # shape is what classify_error tags `upstream_outage` (breaker-tripping).
        self._error_504_for = error_504_for_mal_ids or set()
        # Media MAL has deleted. Unlike the 504 set this is permanent, so
        # the sweep raises a delete candidate and backs the row off instead
        # of retrying it every night.
        self._error_404_for = error_404_for_mal_ids or set()
        self.refresh_calls: list[int] = []
        self._search_title_returns = search_title_returns or {}
        self._search_title_error_for_seed = search_title_error_for_seed
        self.search_title_calls: list[int] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def refresh_anime(self, mal_id: int) -> dict:
        self.refresh_calls.append(mal_id)
        if self._error_for_all is not None:
            raise self._error_for_all
        if mal_id in self._error_504_for:
            raise _http_504()
        if mal_id in self._error_404_for:
            raise _http_404()
        if self._error_for is not None and mal_id == self._error_for:
            raise RuntimeError(f"simulated MAL failure for {mal_id}")
        return self._payloads[mal_id]

    @staticmethod
    def extract_information(payload: dict) -> dict:
        return payload

    async def search_title(
        self,
        title=None,
        excluded_mal_ids=None,
        initial_search_limit=3,
        progress=None,
        seed_mal_id=None,
        seed_payload=None,
    ):
        self.search_title_calls.append(seed_mal_id)
        if (
            self._search_title_error_for_seed is not None
            and seed_mal_id == self._search_title_error_for_seed
        ):
            raise RuntimeError(f"simulated MAL outage during BFS for seed {seed_mal_id}")
        if seed_mal_id in self._error_404_for:
            # What the real seed fetch raises for a deleted id: `search_title`
            # passes `seed_mal_id`, so MAL's 404 comes back from the exact-id
            # path as MalIdNotFoundError — NOT the AnimeNotFoundError a fuzzy
            # `q=` miss raises. The two are siblings, so the probe's seed
            # handler has to name both.
            raise MalIdNotFoundError(seed_mal_id)
        return self._search_title_returns.get(seed_mal_id, ([], {}, set()))


def _payload(
    score: float | None = 7.5,
    scored_by: int = 1000,
    episodes: int | None = 12,
    airing_status: str = "Finished Airing",
    aired_to: str | None = "2020-06-30",
    aired_to_year: int | None = None,
) -> dict:
    return {
        "score": score,
        "scored_by": scored_by,
        "episodes": episodes,
        "airing_status": airing_status,
        "aired_to": aired_to,
        "aired_to_year": aired_to_year,
    }


# ---------------------------------------------------------------------------
# _apply_media_diff (pure unit tests)
# ---------------------------------------------------------------------------


def test_diff_no_change_returns_false():
    """Asserting the sink is EMPTY, not just that `changed` is False: a score write below
    the threshold doesn't flip `changed`, so one that never settled would flood
    result_summary on every sweep with this test still green."""
    media = Media(**media_kwargs(anime_id=1, mal_id=1, score=7.5, scored_by=1000, episodes=12,
        airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    ))
    sink: list[dict] = []

    assert _apply_media_diff(media, _payload(), diff_sink=sink) is False
    assert sink == []


def test_diff_sink_captures_dynamic_field_changes():
    """The v2 result_summary capture: when diff_sink is supplied, every
    written field lands as a {field, old, new} entry so admins can read
    "what did MAL move?" off the detail page."""
    media = Media(**media_kwargs(
        anime_id=1, mal_id=1, score=7.5, scored_by=1000, episodes=12,
        airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    ))
    sink: list[dict] = []
    _apply_media_diff(
        media,
        _payload(score=8.0, scored_by=1200, episodes=13),
        diff_sink=sink,
    )
    captured = {e["field"]: (e["old"], e["new"]) for e in sink}
    assert captured["score"] == (7.5, 8.0)
    assert captured["scored_by"] == (1000, 1200)
    assert captured["episodes"] == (12, 13)


def test_diff_sink_serializes_date_to_iso_string():
    """aired_to is a date — JSONB serialization via json.dumps would
    crash if we stuffed the raw object into result_summary."""
    media = Media(**media_kwargs(
        anime_id=1, mal_id=1, score=7.5, scored_by=1000, episodes=12,
        airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    ))
    sink: list[dict] = []
    _apply_media_diff(
        media,
        _payload(aired_to="2021-06-30"),
        diff_sink=sink,
    )
    captured = {e["field"]: (e["old"], e["new"]) for e in sink}
    assert captured["aired_to"] == ("2020-06-30", "2021-06-30")
    # The whole sink must json-serialize cleanly — same call json.dumps
    # makes inside SQLAlchemy's JSONB serializer.
    json.dumps(sink)


def test_diff_sink_skipped_when_none():
    """Absent diff_sink is the production default — must not raise or
    do extra work."""
    media = Media(**media_kwargs(
        anime_id=1, mal_id=1, score=7.5, scored_by=1000, episodes=12,
        airing_status="Finished Airing", aired_to=None,
    ))
    _apply_media_diff(media, _payload(score=8.0))


def test_diff_score_change_returns_true():
    media = Media(**media_kwargs(anime_id=1, mal_id=1, score=7.5, scored_by=1000, episodes=12,
        airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    ))
    assert _apply_media_diff(media, _payload(score=8.0)) is True
    assert media.score == 8.0


def test_diff_episodes_was_null_logs_only(caplog):
    media = Media(**media_kwargs(anime_id=1, mal_id=42, score=7.5, scored_by=1000, episodes=None,
        airing_status="Currently Airing", aired_to=None, title="Some Show",
    ))
    with caplog.at_level(logging.INFO, logger="app.services.scrape_dispatcher"):
        changed = _apply_media_diff(media, _payload(episodes=24, airing_status="Currently Airing", aired_to=None))
    assert changed is True
    assert media.episodes == 24
    assert any("Episode count revealed" in r.message for r in caplog.records)


def test_diff_small_vote_drift_below_threshold_returns_false():
    """A +1 vote on a high-vote anime moves scored_by but the weighted
    delta is essentially zero — must not reset the stability counter."""
    media = Media(**media_kwargs(anime_id=1, mal_id=1, score=8.5, scored_by=5_000_000, episodes=12,
        airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    ))
    payload = _payload(score=8.5, scored_by=5_000_001, episodes=12, aired_to="2020-06-30")
    assert _apply_media_diff(media, payload) is False
    # But the value is still written through — data freshness.
    assert media.scored_by == 5_000_001


def test_diff_borderline_score_change_below_threshold_returns_false():
    """+0.005 score on 1k votes — weighted delta ~0.015, below 0.05."""
    media = Media(**media_kwargs(anime_id=1, mal_id=1, score=7.500, scored_by=1000, episodes=12,
        airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    ))
    payload = _payload(score=7.505, scored_by=1000)
    assert _apply_media_diff(media, payload) is False
    assert media.score == 7.505


def test_diff_score_appears_is_a_structural_change():
    """score going from None (anime not yet rated) to a real value is a
    real-world transition — must reset the counter regardless of the
    weighted threshold."""
    media = Media(**media_kwargs(anime_id=1, mal_id=1, score=None, scored_by=0, episodes=12,
        airing_status="Currently Airing", aired_to=None,
    ))
    payload = _payload(score=8.0, scored_by=500, airing_status="Currently Airing", aired_to=None)
    assert _apply_media_diff(media, payload) is True
    assert media.score == 8.0
    assert media.scored_by == 500


def test_diff_refuses_to_clobber_airing_status_with_none():
    """airing_status is NOT NULL — a missing field in MAL payload (rare,
    defensive) must not blow up the row."""
    media = Media(**media_kwargs(anime_id=1, mal_id=1, score=7.5, scored_by=1000, episodes=12,
        airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    ))
    payload = _payload()
    payload["airing_status"] = None
    assert _apply_media_diff(media, payload) is False
    assert media.airing_status == "Finished Airing"


def test_diff_refuses_to_clobber_score_with_omitted_field():
    """MAL's scored_by is None or > 0; extract_information coerces None
    to 0 for the not-null insert column. A 0/None value during a refresh
    means MAL omitted the field — refuse to overwrite a populated count."""
    media = Media(**media_kwargs(anime_id=1, mal_id=1, score=8.5, scored_by=5_000_000, episodes=12,
        airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    ))
    payload = _payload(score=None, scored_by=0)
    assert _apply_media_diff(media, payload) is False
    assert media.score == 8.5
    assert media.scored_by == 5_000_000


@pytest.mark.parametrize(("ours", "mals", "status", "after"), [
    pytest.param(("2027-01-01", None), (None, 2027), "Finished Airing", (None, 2027), id="year-replaces-date"),
    pytest.param((None, 2027), ("2027-03-28", None), "Finished Airing", ("2027-03-28", None), id="date-replaces-year"),
    pytest.param((None, 2027), (None, 2027), "Finished Airing", (None, 2027), id="same-year"),
    pytest.param((None, 2027), (None, 2028), "Finished Airing", (None, 2028), id="year-moved"),
    # MAL may leave an end out of one response.
    pytest.param(("2027-03-28", None), (None, None), "Finished Airing", ("2027-03-28", None), id="date-omitted"),
    pytest.param((None, 2027), (None, None), "Finished Airing", (None, 2027), id="year-omitted"),
    pytest.param(("2027-03-28", None), (None, None), "Currently Airing", ("2027-03-28", None), id="date-omitted-airing"),
    pytest.param((None, None), (None, 2027), "Finished Airing", (None, 2027), id="year-revealed"),
    pytest.param(("2027-05-28", None), (None, None), "Not yet aired", (None, None), id="date-withdrawn"),
    pytest.param((None, 2027), (None, None), "Not yet aired", (None, None), id="year-withdrawn"),
])
def test_an_end_follows_what_mal_gives(ours, mals, status, after):
    """Date and year replace each other, since the table takes only one, and a second identical
    refresh changes nothing: one that did would log the same change every night and never let the
    media settle."""
    day, year = ours
    media = Media(**media_kwargs(anime_id=1, mal_id=1, score=7.5, scored_by=1000, episodes=12,
        airing_status=status, aired_to=date.fromisoformat(day) if day else None, aired_to_year=year,
    ))
    payload = _payload(airing_status=status, aired_to=mals[0], aired_to_year=mals[1])
    sink: list[dict] = []
    assert _apply_media_diff(media, payload, diff_sink=sink) is (ours != after)
    assert (media.aired_to and media.aired_to.isoformat(), media.aired_to_year) == after
    assert {(e["field"], e["old"], e["new"]) for e in sink} == {
        (f, old, new) for f, old, new in zip(("aired_to", "aired_to_year"), ours, after, strict=True) if old != new
    }

    again: list[dict] = []
    assert _apply_media_diff(media, payload, diff_sink=again) is False
    assert again == []


# ---------------------------------------------------------------------------
# _apply_metadata_diff (mutates Media; embedding regen monkeypatched)
# ---------------------------------------------------------------------------


_METADATA_BASE = {
    "title": "Title",
    "name_eng": "English Title",
    "name_jap": "日本語タイトル",
    "other_names": [],
    "description": "Plot.",
    "cover_image": "https://example/cover.jpg",
    "age_rating": "PG-13 - Teens 13 or older",
    "original_source": "Manga",
}


def _metadata_payload(**overrides) -> dict:
    """Minimum metadata-bucket fields. Pass overrides to mutate any
    single field; pass None explicitly to exercise the "MAL omitted the
    field" guard."""
    return {**_METADATA_BASE, **overrides}


def _aligned_media(mal_id: int, **media_overrides):
    """Build a Media whose metadata fields already match _METADATA_BASE,
    so a diff with an unmodified `_metadata_payload()` is a no-op. Pass
    overrides to mutate one field at a time — that's the only delta the
    diff should pick up."""
    return Media(**media_kwargs(
        anime_id=1, mal_id=mal_id, **{**_METADATA_BASE, **media_overrides},
    ))


def _patch_regen(monkeypatch) -> list[dict]:
    """Capture calls to regenerate_media_embedding so the metadata diff
    tests don't pay the ~30 ms encode and don't require a real
    MediaSearch row. Returns a list the test asserts against."""
    calls: list[dict] = []

    async def fake_regen(session, media_id, *, title_texts, description_text):
        calls.append({
            "media_id": media_id,
            "title_texts": list(title_texts),
            "description_text": description_text,
        })

    monkeypatch.setattr(
        "app.services.scrape_dispatcher.regenerate_media_embedding", fake_regen,
    )
    return calls


@pytest.mark.asyncio
async def test_metadata_diff_no_change_returns_false(monkeypatch):
    calls = _patch_regen(monkeypatch)
    media = _aligned_media(mal_id=1)
    assert await _apply_metadata_diff(None, media, _metadata_payload()) is False
    assert calls == []


@pytest.mark.asyncio
async def test_metadata_diff_description_change_regenerates_embedding(monkeypatch):
    """Description drift (e.g. MAL replaces a placeholder synopsis with a
    real one) flips the diff and re-encodes — search hits the new text on
    the next request."""
    calls = _patch_regen(monkeypatch)
    media = _aligned_media(mal_id=1, description="Old plot.")
    assert await _apply_metadata_diff(
        None, media, _metadata_payload(description="Fresh plot."),
    ) is True
    assert media.description == "Fresh plot."
    assert len(calls) == 1
    assert calls[0]["description_text"] == "Fresh plot."


@pytest.mark.asyncio
async def test_metadata_diff_cover_only_change_skips_embedding(monkeypatch):
    """Cover image is not part of any embedding text — a cover-only
    update should write the column without paying for an encode."""
    calls = _patch_regen(monkeypatch)
    media = _aligned_media(mal_id=1, cover_image="https://example/old.jpg")
    payload = _metadata_payload(cover_image="https://example/new.jpg")
    assert await _apply_metadata_diff(None, media, payload) is True
    assert media.cover_image == "https://example/new.jpg"
    assert calls == []


@pytest.mark.asyncio
async def test_metadata_diff_title_change_regenerates_embedding(monkeypatch):
    """Title sits inside the description-embedding text too (`title +
    description` mix), so a title-only change still requires re-encoding
    both."""
    calls = _patch_regen(monkeypatch)
    media = _aligned_media(mal_id=1, title="Old Title")
    assert await _apply_metadata_diff(
        None, media, _metadata_payload(title="New Title"),
    ) is True
    assert media.title == "New Title"
    assert len(calls) == 1
    assert "New Title" in calls[0]["title_texts"]


@pytest.mark.asyncio
async def test_metadata_diff_none_passthrough_does_not_clobber(monkeypatch):
    """Mirrors the volatile bucket's None-guard: a missing field in the
    refresh payload (rare, defensive) must not overwrite a populated
    column with NULL."""
    calls = _patch_regen(monkeypatch)
    media = _aligned_media(mal_id=1, name_eng="Existing English")
    payload = _metadata_payload(name_eng=None)
    assert await _apply_metadata_diff(None, media, payload) is False
    assert media.name_eng == "Existing English"
    assert calls == []


@pytest.mark.asyncio
async def test_metadata_diff_name_eng_revealed_regenerates_embedding(monkeypatch):
    """English title arriving late (announcement → simulcast licensing)
    is the most common metadata change on MAL — must regenerate the
    embedding, which encodes the titles."""
    calls = _patch_regen(monkeypatch)
    media = _aligned_media(mal_id=1, name_eng=None)
    assert await _apply_metadata_diff(
        None, media, _metadata_payload(name_eng="New English"),
    ) is True
    assert media.name_eng == "New English"
    assert len(calls) == 1
    assert "New English" in calls[0]["title_texts"]


@pytest.mark.asyncio
async def test_metadata_diff_other_names_no_change_skips_regen(monkeypatch):
    """`other_names` is JSON list. Identical content (same order) is the
    common case for a steady-state refresh — no regen, no write."""
    calls = _patch_regen(monkeypatch)
    media = _aligned_media(mal_id=1, other_names=["alpha", "beta"])
    payload = _metadata_payload(other_names=["alpha", "beta"])
    assert await _apply_metadata_diff(None, media, payload) is False
    assert calls == []


@pytest.mark.asyncio
async def test_metadata_diff_other_names_reorder_skips_regen(monkeypatch):
    """MAL doesn't return title_synonyms in a stable order — a pure
    reorder must not fire the ~30 ms embedding regen on noise."""
    calls = _patch_regen(monkeypatch)
    media = _aligned_media(mal_id=1, other_names=["alpha", "beta"])
    payload = _metadata_payload(other_names=["beta", "alpha"])
    assert await _apply_metadata_diff(None, media, payload) is False
    assert calls == []


@pytest.mark.asyncio
async def test_metadata_diff_other_names_added_regenerates_embedding(monkeypatch):
    """A new synonym landing on MAL must regenerate the embedding, which
    encodes the titles."""
    calls = _patch_regen(monkeypatch)
    media = _aligned_media(mal_id=1, other_names=["alpha"])
    payload = _metadata_payload(other_names=["alpha", "beta"])
    assert await _apply_metadata_diff(None, media, payload) is True
    assert media.other_names == ["alpha", "beta"]
    assert len(calls) == 1
    assert "beta" in calls[0]["title_texts"]


@pytest.mark.asyncio
async def test_metadata_diff_media_type_self_heal_writes_enum_member(monkeypatch):
    """v0.14.14 regression guard (the "Demons' Crest" crash): the media_type
    self-heal must assign a MediaType ENUM MEMBER, not the translated bare
    string. SQLAlchemy only coerces the Enum column at flush, and the sweep
    reads `media.media_type.value` in reclassify (same savepoint, pre-commit) —
    a bare str there raised "'str' object has no attribute 'value'"."""
    _patch_regen(monkeypatch)
    media = _aligned_media(mal_id=1, media_type=MediaType.TV)
    assert await _apply_metadata_diff(
        None, media, _metadata_payload(media_type="ONA"),
    ) is True
    assert media.media_type is MediaType.ONA
    # The exact access that crashed on a bare str.
    assert media.media_type.value == "ONA"


@pytest.mark.asyncio
async def test_metadata_diff_media_type_skips_untranslatable_value(monkeypatch):
    """A freak music/cm/pv (passed through un-translated for the scrape-time
    skip rule) isn't a valid MediaType member — the guard skips it rather
    than crash the savepoint on a row already in the catalog."""
    _patch_regen(monkeypatch)
    media = _aligned_media(mal_id=1, media_type=MediaType.TV)
    assert await _apply_metadata_diff(
        None, media, _metadata_payload(media_type="music"),
    ) is False
    assert media.media_type is MediaType.TV


@pytest.mark.asyncio
async def test_metadata_diff_season_name_self_heal_writes_enum_member(monkeypatch):
    """anime_season_name is Enum(SeasonType) — same enum-coercion hazard as
    media_type: a bare-string write breaks any later `.value` read before
    flush, so the self-heal must assign the SeasonType member."""
    _patch_regen(monkeypatch)
    media = _aligned_media(mal_id=1, anime_season_name=SeasonType.Winter)
    assert await _apply_metadata_diff(
        None, media, _metadata_payload(anime_season_name="Spring"),
    ) is True
    assert media.anime_season_name is SeasonType.Spring
    assert media.anime_season_name.value == "Spring"


_PREMIERE = ("aired_from", "anime_season_name", "anime_season_year")
_FALL_26 = ("2026-10-06", "Fall", 2026)


@pytest.mark.parametrize(("ours", "mals", "status", "after"), [
    # A bare year is an answer: it replaces a season and a date MAL no longer gives.
    pytest.param(_FALL_26, (None, None, 2027), "Not yet aired", (None, None, 2027), id="year-replaces-date"),
    pytest.param(("2011-01-01", "Winter", 2011), (None, None, 2011), "Finished Airing", (None, None, 2011),
                 id="year-replaces-date-once-aired"),
    pytest.param((None, None, 2027), ("2027-07-05", "Summer", 2027), "Not yet aired", ("2027-07-05", "Summer", 2027),
                 id="date-replaces-year"),
    pytest.param((None, None, 2027), (None, None, 2027), "Not yet aired", (None, None, 2027), id="same-year"),
    # Date, season and year all gone from an entry still to air: MAL withdrew the premiere.
    pytest.param(_FALL_26, (None, None, None), "Not yet aired", (None, None, None), id="withdrawn"),
    pytest.param((None, None, 2027), (None, None, None), "Not yet aired", (None, None, None), id="year-withdrawn"),
    # A date alone may be a transient omission, as may all three on an aired media.
    pytest.param(_FALL_26, (None, "Fall", 2026), "Not yet aired", _FALL_26, id="date-omitted"),
    pytest.param(_FALL_26, (None, None, None), "Finished Airing", _FALL_26, id="omitted-once-aired"),
    # Beside another season, our date belongs to the premiere MAL moved.
    pytest.param(_FALL_26, (None, "Winter", 2027), "Not yet aired", (None, "Winter", 2027), id="season-moved-undated"),
    # MAL can name a season beside a bare year.
    pytest.param((None, None, 2001), (None, "Winter", 2001), "Finished Airing", (None, "Winter", 2001), id="season-alone"),
])
async def test_a_premiere_follows_what_mal_gives(monkeypatch, ours, mals, status, after):
    """Date, season and year move together, and a second identical refresh changes nothing: one
    that did would log the same change every night."""
    _patch_regen(monkeypatch)
    day, season, year = ours
    media = _aligned_media(
        mal_id=1, aired_from=date.fromisoformat(day) if day else None,
        anime_season_name=SeasonType(season) if season else None, anime_season_year=year,
    )
    payload = _metadata_payload(airing_status=status, **dict(zip(_PREMIERE, mals, strict=True)))
    sink: list[dict] = []
    assert await _apply_metadata_diff(None, media, payload, diff_sink=sink) is (ours != after)
    held = (media.aired_from and media.aired_from.isoformat(), media.anime_season_name, media.anime_season_year)
    assert held == after
    assert {(e["field"], e["old"], e["new"]) for e in sink} == {
        (f, old, new) for f, old, new in zip(_PREMIERE, ours, after, strict=True) if old != new
    }

    again: list[dict] = []
    assert await _apply_metadata_diff(None, media, payload, diff_sink=again) is False
    assert again == []


# ---------------------------------------------------------------------------
# _apply_genre_diff + _apply_studio_diff (use db_session)
# ---------------------------------------------------------------------------


async def _seed_genres(db_session, names: list[str]) -> dict[str, Genre]:
    """Create Genre rows with unique names so two test runs in the same
    session don't violate the `unique` constraint. The genre_type is
    fixed to Genres — the diff helper doesn't read genre_type."""
    objs = {}
    for name in names:
        genre = Genre(name=name, genre_type=GenreType.Genres)
        db_session.add(genre)
        objs[name] = genre
    await db_session.flush()
    return objs


async def _build_media_with_taxonomy(
    db_session, mal_id: int,
    genre_names: list[str] | None = None,
    studio_names: list[str] | None = None,
) -> Media:
    """Anime + Media with optional MediaGenre / MediaStudio rows wired
    up. Re-fetched with the sweep's eager-load shape so the diff helpers
    can read `media.media_genre` / `media.media_studio` without tripping
    `lazy="raise"`."""
    anime = Anime(mal_id=mal_id * 10, title=f"A{mal_id}")
    db_session.add(anime)
    await db_session.flush()
    media = Media(**media_kwargs(anime_id=anime.id, mal_id=mal_id))
    db_session.add(media)
    await db_session.flush()
    for name in genre_names or []:
        g = Genre(name=name, genre_type=GenreType.Genres)
        db_session.add(g)
        await db_session.flush()
        db_session.add(MediaGenre(media_id=media.id, genre_id=g.id))
    for name in studio_names or []:
        s = Studio(name=name)
        db_session.add(s)
        await db_session.flush()
        db_session.add(MediaStudio(media_id=media.id, studio_id=s.id))
    await db_session.flush()
    result = await db_session.execute(
        select(Media).where(Media.id == media.id).options(
            selectinload(Media.media_genre).selectinload(MediaGenre.genre),
            selectinload(Media.media_studio).selectinload(MediaStudio.studio),
        )
    )
    return result.scalars().first()


@pytest.mark.asyncio
async def test_genre_diff_no_change_returns_none(db_session):
    media = await _build_media_with_taxonomy(
        db_session, mal_id=-95000, genre_names=["GD_Action_0"],
    )
    assert await _apply_genre_diff(
        db_session, media, {"genres": ["GD_Action_0"]},
    ) is None


@pytest.mark.asyncio
async def test_genre_diff_known_addition_applied(db_session):
    """Pure addition where every new tag is already in the genre table
    is the routine case (MAL retroactively tags an old show with an
    existing Theme). Append the M2M rows silently — the bell still
    reports `applied_count` for transparency."""
    media = await _build_media_with_taxonomy(
        db_session, mal_id=-95001, genre_names=["GD_Action_1"],
    )
    # Seed the addition target as a known genre.
    await _seed_genres(db_session, ["GD_Drama_1"])

    report = await _apply_genre_diff(
        db_session, media, {"genres": ["GD_Action_1", "GD_Drama_1"]},
    )
    assert report is not None
    assert report["kind"] == "applied"
    assert report["unknown_tags"] == []

    # Verify the M2M row landed.
    result = await db_session.execute(
        select(MediaGenre).where(MediaGenre.media_id == media.id)
    )
    rows = result.scalars().all()
    assert len(rows) == 2


@pytest.mark.asyncio
async def test_genre_diff_unknown_addition_applies_known_skips_unknown(db_session):
    """v0.14.5 policy change: known additions land even when an unknown
    tag is also in the diff. The unknown one stays out of the M2M
    (don't silently seed new genres — the seed table is the deliberate
    source of truth) but is surfaced in unknown_tags so the admin can
    add it to the seeder and pick it up next sweep."""
    media = await _build_media_with_taxonomy(
        db_session, mal_id=-95002, genre_names=["GD_Action_2"],
    )
    await _seed_genres(db_session, ["GD_KnownAdded_2"])

    report = await _apply_genre_diff(
        db_session, media,
        {"genres": ["GD_Action_2", "GD_KnownAdded_2", "GD_NewTag_2"]},
    )
    assert report is not None
    assert report["kind"] == "applied_with_unknowns"
    assert report["unknown_tags"] == ["GD_NewTag_2"]

    # Known addition (GD_KnownAdded_2) landed; unknown one (GD_NewTag_2)
    # stayed out. Original genre is untouched.
    result = await db_session.execute(
        select(MediaGenre).where(MediaGenre.media_id == media.id)
    )
    rows = result.scalars().all()
    assert len(rows) == 2


@pytest.mark.asyncio
async def test_genre_diff_removal_applied(db_session):
    """v0.14.5 policy: removals now apply. The audit log captures the
    before/after so rollback is a matter of re-reading the relevant
    job's per-media diff."""
    media = await _build_media_with_taxonomy(
        db_session, mal_id=-95003, genre_names=["GD_Action_3", "GD_Drama_3"],
    )

    report = await _apply_genre_diff(
        db_session, media, {"genres": ["GD_Action_3"]},
    )
    assert report is not None
    assert report["kind"] == "applied"

    # The dropped MediaGenre row is gone.
    result = await db_session.execute(
        select(MediaGenre).where(MediaGenre.media_id == media.id)
    )
    rows = result.scalars().all()
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_genre_diff_replacement_applied(db_session):
    """v0.14.5 policy: add + remove in the same diff both land in one
    pass. The old genre is removed, the new one inserted."""
    media = await _build_media_with_taxonomy(
        db_session, mal_id=-95004, genre_names=["GD_Action_4"],
    )
    await _seed_genres(db_session, ["GD_Drama_4"])

    report = await _apply_genre_diff(
        db_session, media, {"genres": ["GD_Drama_4"]},
    )
    assert report is not None
    assert report["kind"] == "applied"

    # Both changes landed: GD_Action_4 removed, GD_Drama_4 inserted.
    result = await db_session.execute(
        select(MediaGenre).where(MediaGenre.media_id == media.id)
        .options(selectinload(MediaGenre.genre))
    )
    rows = result.scalars().all()
    assert {r.genre.name for r in rows} == {"GD_Drama_4"}


@pytest.mark.asyncio
async def test_studio_diff_no_change_returns_none(db_session):
    media = await _build_media_with_taxonomy(
        db_session, mal_id=-96000, studio_names=["SD_Madhouse_0"],
    )
    assert await _apply_studio_diff(
        db_session, media, {"studio": ["SD_Madhouse_0"]},
    ) is None


@pytest.mark.asyncio
async def test_studio_diff_addition_applied_auto_creates_new_studio(db_session):
    """v0.14.5 policy: studio additions apply, including for studio
    names we've never seen. Studios are a discovered taxonomy (unlike
    genres which we explicitly seed), so a brand-new co-production
    studio gets its own Studio row on first reference."""
    media = await _build_media_with_taxonomy(
        db_session, mal_id=-96001, studio_names=["SD_Madhouse_1"],
    )

    report = await _apply_studio_diff(
        db_session, media, {"studio": ["SD_Madhouse_1", "SD_MAPPA_1"]},
    )
    assert report is not None
    assert report["kind"] == "applied"

    result = await db_session.execute(
        select(MediaStudio).where(MediaStudio.media_id == media.id)
        .options(selectinload(MediaStudio.studio))
    )
    rows = result.scalars().all()
    assert {r.studio.name for r in rows} == {"SD_Madhouse_1", "SD_MAPPA_1"}


@pytest.mark.asyncio
async def test_studio_diff_removal_applied(db_session):
    """Removals delete the MediaStudio row."""
    media = await _build_media_with_taxonomy(
        db_session, mal_id=-96002, studio_names=["SD_Madhouse_2"],
    )

    report = await _apply_studio_diff(db_session, media, {"studio": []})
    assert report is not None
    assert report["kind"] == "applied"

    result = await db_session.execute(
        select(MediaStudio).where(MediaStudio.media_id == media.id)
    )
    rows = result.scalars().all()
    assert len(rows) == 0


async def test_delete_orphaned_removes_only_unlinked_studios(db_session):
    """A studio whose last media link was dropped (the drift-removal
    case) gets cleaned up; a still-linked studio survives."""
    from app.daos.studio_dao import StudioDAO

    # Linked studio — must survive.
    media = await _build_media_with_taxonomy(
        db_session, mal_id=-96010, studio_names=["SD_Linked_10"],
    )
    # Orphan — added with no MediaStudio row.
    orphan = Studio(name="SD_Orphan_10")
    db_session.add(orphan)
    await db_session.flush()

    removed = await StudioDAO().delete_orphaned(db_session)
    assert removed >= 1

    names = {
        s.name for s in (await db_session.execute(select(Studio))).scalars().all()
    }
    assert "SD_Orphan_10" not in names
    assert "SD_Linked_10" in names
    # The surviving studio's link is untouched.
    rows = (await db_session.execute(
        select(MediaStudio).where(MediaStudio.media_id == media.id)
    )).scalars().all()
    assert len(rows) == 1


async def test_the_migration_trims_studios_into_one(db_session):
    """Two spellings become one studio, linked once to a media that had both and still to one that
    had only the untrimmed."""
    both = await _build_media_with_taxonomy(
        db_session, mal_id=-96020, studio_names=["SD_Trim_20", "SD_Trim_20 ", "SD_Kept_20"],
    )
    untrimmed = await db_session.scalar(select(Studio.id).where(Studio.name == "SD_Trim_20 "))
    one = await _build_media_with_taxonomy(db_session, mal_id=-96021, studio_names=["\u200bSD_Alone_21\u3000"])
    db_session.add(MediaStudio(media_id=one.id, studio_id=untrimmed))
    await db_session.flush()

    for statement in migration_module("d6e1a4c08b39").STUDIOS:
        await db_session.execute(text(statement))

    links = (await db_session.execute(
        select(MediaStudio.media_id, Studio.name).join(Studio, Studio.id == MediaStudio.studio_id)
        .where(MediaStudio.media_id.in_([both.id, one.id]))
    )).tuples().all()
    assert sorted(links) == sorted([
        (both.id, "SD_Trim_20"), (both.id, "SD_Kept_20"), (one.id, "SD_Trim_20"), (one.id, "SD_Alone_21"),
    ])
    names = (await db_session.scalars(select(Studio.name).where(Studio.name.contains("SD_Trim_20", autoescape=True)))).all()
    assert names == ["SD_Trim_20"]


# ---------------------------------------------------------------------------
# _refresh_one_anime (uses db_session)
# ---------------------------------------------------------------------------


async def _build_anime_with_one_media(
    db_session, mal_id_a: int, mal_id_m: int, *, freshness: AnimeFreshness | None = None,
    media_freshness: MediaFreshness | None = None, **media_overrides,
) -> Anime:
    anime = Anime(mal_id=mal_id_a, title=f"A{mal_id_a}")
    db_session.add(anime)
    await db_session.flush()
    if freshness is not None:
        freshness.anime_id = anime.id
        db_session.add(freshness)
    media = Media(**media_kwargs(anime_id=anime.id, mal_id=mal_id_m, **media_overrides))
    db_session.add(media)
    await db_session.flush()
    if media_freshness is not None:
        media_freshness.media_id = media.id
        db_session.add(media_freshness)
    await db_session.flush()
    # Re-fetch so the relationships line up with the eager-loaded shape
    # the dispatcher gets from select_due_for_sweep.
    result = await db_session.execute(
        select(Anime).where(Anime.id == anime.id).options(
            selectinload(Anime.media).options(
                selectinload(Media.freshness),
                selectinload(Media.relation_edges),
                selectinload(Media.media_genre).selectinload(MediaGenre.genre),
                selectinload(Media.media_studio).selectinload(MediaStudio.studio),
            ),
            selectinload(Anime.freshness),
        )
    )
    return result.scalars().first()


@pytest.mark.asyncio
async def test_refresh_increments_counter_when_unchanged(db_session):
    anime = await _build_anime_with_one_media(
        db_session, mal_id_a=-9001, mal_id_m=-9101,
        freshness=AnimeFreshness(last_checked_at=datetime.now(UTC) - timedelta(days=1), stable_check_count=5),
        media_freshness=MediaFreshness(last_checked_at=datetime.now(UTC) - timedelta(days=1)),
        score=7.5, scored_by=1000, episodes=12, airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    )
    media_mal_id = anime.media[0].mal_id
    scraper = _FakeScraper({media_mal_id: _payload()})

    result = await _refresh_one_anime(db_session, anime, anime.media, scraper)
    _advance_anime_freshness(anime, result.volatile_changed, result.is_currently_airing)

    assert result.volatile_changed is False
    assert result.is_currently_airing is False
    assert result.raw_payloads == {media_mal_id: _payload()}
    assert anime.freshness.stable_check_count == 6


@pytest.mark.asyncio
async def test_refresh_resets_counter_on_score_change(db_session):
    anime = await _build_anime_with_one_media(
        db_session, mal_id_a=-9002, mal_id_m=-9102,
        freshness=AnimeFreshness(last_checked_at=datetime.now(UTC) - timedelta(days=1), stable_check_count=7),
        media_freshness=MediaFreshness(last_checked_at=datetime.now(UTC) - timedelta(days=1)),
        score=7.5, scored_by=1000, episodes=12, airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    )
    media_mal_id = anime.media[0].mal_id
    scraper = _FakeScraper({media_mal_id: _payload(score=8.0)})

    result = await _refresh_one_anime(db_session, anime, anime.media, scraper)
    _advance_anime_freshness(anime, result.volatile_changed, result.is_currently_airing)

    assert result.volatile_changed is True
    assert anime.freshness.stable_check_count == 0
    assert anime.media[0].score == 8.0


@pytest.mark.asyncio
async def test_refresh_currently_airing_resets_counter_without_diff(db_session):
    """A live show must always reset to 0 even when the payload is
    identical — so the next sweep still picks it up via tier 1 (not tier
    2's stable<3). Belt-and-braces against drift."""
    anime = await _build_anime_with_one_media(
        db_session, mal_id_a=-9003, mal_id_m=-9103,
        freshness=AnimeFreshness(last_checked_at=datetime.now(UTC) - timedelta(days=1), stable_check_count=4),
        media_freshness=MediaFreshness(last_checked_at=datetime.now(UTC) - timedelta(days=1)),
        score=7.5, scored_by=1000, episodes=12, airing_status="Currently Airing",
        aired_to=None,
    )
    media_mal_id = anime.media[0].mal_id
    scraper = _FakeScraper({media_mal_id: _payload(airing_status="Currently Airing", aired_to=None)})

    result = await _refresh_one_anime(db_session, anime, anime.media, scraper)
    _advance_anime_freshness(anime, result.volatile_changed, result.is_currently_airing)

    assert result.volatile_changed is False
    assert result.is_currently_airing is True
    assert anime.freshness.stable_check_count == 0


@pytest.mark.asyncio
async def test_refresh_bumps_last_checked_even_when_unchanged(db_session):
    old_anime_ts = datetime.now(UTC) - timedelta(days=30)
    old_media_ts = datetime.now(UTC) - timedelta(days=30)
    anime = await _build_anime_with_one_media(
        db_session, mal_id_a=-9004, mal_id_m=-9104,
        freshness=AnimeFreshness(last_checked_at=old_anime_ts, stable_check_count=10),
        media_freshness=MediaFreshness(last_checked_at=old_media_ts),
        score=7.5, scored_by=1000, episodes=12, airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    )
    media_mal_id = anime.media[0].mal_id
    scraper = _FakeScraper({media_mal_id: _payload()})

    result = await _refresh_one_anime(db_session, anime, anime.media, scraper)
    _advance_anime_freshness(anime, result.volatile_changed, result.is_currently_airing)

    assert anime.freshness.last_checked_at > old_anime_ts
    assert anime.media[0].freshness.last_checked_at > old_media_ts


@pytest.mark.asyncio
async def test_refresh_rewrites_relation_edges_from_full_payload(db_session):
    """Step 1 of the sweep refreshes `MediaRelationEdges` from the MAL v2
    detail payload's bundled `related_anime` block. No extra MAL hit — the
    relations are already in the response that the dispatcher uses for
    canonical-field diffing. Catches MAL changes (new sequels, new
    alt-versions) over the nightly sweep cycle and surfaces bridge edges
    retroactively for pre-v0.14.1 rows."""
    anime = await _build_anime_with_one_media(
        db_session, mal_id_a=-9010, mal_id_m=-9110,
        freshness=AnimeFreshness(last_checked_at=datetime.now(UTC) - timedelta(days=1)),
        media_freshness=MediaFreshness(last_checked_at=datetime.now(UTC) - timedelta(days=1)),
        score=7.5, scored_by=1000, episodes=12, airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    )
    # Seed an existing sidecar with one stale edge; the detail payload
    # returns two anime relations, so the rewrite should replace this.
    db_session.add(MediaRelationEdges(media_id=anime.media[0].id, edges=[[-1, "sequel"]]))
    await db_session.flush()
    await db_session.refresh(anime.media[0], ["relation_edges"])

    media_mal_id = anime.media[0].mal_id
    raw_with_relations = {
        **_payload(),
        "related_anime": [
            {"node": {"id": 100}, "relation_type": "sequel"},
            {"node": {"id": 200}, "relation_type": "side_story"},
            {"node": {"id": 999}, "relation_type": "adaptation"},
        ],
    }
    scraper = _FakeScraper({media_mal_id: raw_with_relations})

    await _refresh_one_anime(db_session, anime, anime.media, scraper)

    # Adaptation filtered (excluded relation type); related_anime carries
    # anime only, so no per-entry media-type check is needed.
    assert anime.media[0].relation_edges.edges == [
        [100, "sequel"],
        [200, "side_story"],
    ]


@pytest.mark.asyncio
async def test_refresh_creates_missing_sidecars_defensively(db_session):
    """Dispatcher must not crash on a row that's missing its sidecar —
    save_service from 7b creates them on insert and the migration
    backfilled existing rows, but a legacy/seed row could still be
    bare."""
    anime = await _build_anime_with_one_media(
        db_session, mal_id_a=-9005, mal_id_m=-9105,
        freshness=None, media_freshness=None,
        score=7.5, scored_by=1000, episodes=12, airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    )
    assert anime.freshness is None
    assert anime.media[0].freshness is None
    media_mal_id = anime.media[0].mal_id
    scraper = _FakeScraper({media_mal_id: _payload()})

    result = await _refresh_one_anime(db_session, anime, anime.media, scraper)
    assert anime.media[0].freshness is not None
    _advance_anime_freshness(anime, result.volatile_changed, result.is_currently_airing)

    assert anime.freshness is not None
    assert anime.freshness.stable_check_count == 0


# ---------------------------------------------------------------------------
# Hentai self-defense: sweep removal + blacklist (v0.14.14)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_refresh_hentai_genre_removes_anime_and_blacklists(db_session):
    """A media that MAL flipped to the Hentai genre makes the sweep delete
    the whole anime (cascade) and blacklist its media mal_ids, returning a
    HentaiRemoval marker — mirroring the fresh-scrape BFS skip."""
    anime = await _build_anime_with_one_media(
        db_session, mal_id_a=-9310, mal_id_m=-9410,
        score=7.5, scored_by=1000, episodes=12, airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    )
    media_mal_id = anime.media[0].mal_id
    anime_uuid = str(anime.uuid)
    scraper = _FakeScraper({media_mal_id: {"genres": ["Comedy", "Hentai"]}})

    result = await _refresh_one_anime(db_session, anime, anime.media, scraper)

    assert isinstance(result, HentaiRemoval)
    assert result.anime_uuid == anime_uuid
    assert result.mal_ids == [media_mal_id]
    # Anime + its media are gone via the Core cascade delete.
    assert (await db_session.execute(
        select(Anime).where(Anime.mal_id == -9310)
    )).scalars().first() is None
    assert (await db_session.execute(
        select(Media).where(Media.mal_id == media_mal_id)
    )).scalars().first() is None
    # Blacklisted so a later probe/search BFS can't re-add it.
    unwanted = (await db_session.execute(
        select(MediaUnwanted).where(MediaUnwanted.mal_id == media_mal_id)
    )).scalars().first()
    assert unwanted is not None
    assert unwanted.reason == "Hentai"


@pytest.mark.asyncio
async def test_refresh_hentai_rx_rating_without_genre_tag_removes(db_session):
    """The Rx age rating triggers removal even when the genre list omits the
    Hentai tag — the hardening signal beyond the genre string."""
    anime = await _build_anime_with_one_media(
        db_session, mal_id_a=-9311, mal_id_m=-9411,
        score=7.5, scored_by=1000, episodes=12, airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    )
    media_mal_id = anime.media[0].mal_id
    scraper = _FakeScraper(
        {media_mal_id: {"genres": ["Comedy"], "age_rating": "Rx - Hentai"}},
    )

    result = await _refresh_one_anime(db_session, anime, anime.media, scraper)

    assert isinstance(result, HentaiRemoval)
    assert (await db_session.execute(
        select(Anime).where(Anime.mal_id == -9311)
    )).scalars().first() is None
    unwanted = (await db_session.execute(
        select(MediaUnwanted).where(MediaUnwanted.mal_id == media_mal_id)
    )).scalars().first()
    assert unwanted is not None and unwanted.reason == "Hentai"


@pytest.mark.asyncio
async def test_refresh_non_hentai_is_not_removed(db_session):
    """A normal refresh must not trip the hentai removal — the anime stays.
    Query by PK, not mal_id: a clean refresh runs reclassify, which rewrites
    the umbrella mal_id to the anchor media's."""
    anime = await _build_anime_with_one_media(
        db_session, mal_id_a=-9312, mal_id_m=-9412,
        media_freshness=MediaFreshness(
            last_checked_at=datetime.now(UTC) - timedelta(days=1),
        ),
        score=7.5, scored_by=1000, episodes=12, airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    )
    anime_id = anime.id
    media_mal_id = anime.media[0].mal_id
    scraper = _FakeScraper({media_mal_id: {**_payload(), "genres": ["Action"]}})

    result = await _refresh_one_anime(db_session, anime, anime.media, scraper)

    assert not isinstance(result, HentaiRemoval)
    assert await db_session.get(Anime, anime_id) is not None


@pytest.mark.asyncio
async def test_refresh_advances_per_media_stability_counter(db_session):
    """_refresh_one_anime advances each refreshed media's own
    stable_check_count (v0.14.8): +1 on an unchanged refresh, reset to 0
    on a volatile change."""
    anime = await _build_anime_with_one_media(
        db_session, mal_id_a=-9020, mal_id_m=-9120,
        media_freshness=MediaFreshness(
            last_checked_at=datetime.now(UTC) - timedelta(days=1),
            stable_check_count=4,
        ),
        score=7.5, scored_by=1000, episodes=12, airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    )
    media_mal_id = anime.media[0].mal_id

    # Unchanged refresh → counter climbs.
    await _refresh_one_anime(
        db_session, anime, anime.media, _FakeScraper({media_mal_id: _payload()}),
    )
    assert anime.media[0].freshness.stable_check_count == 5

    # Score change → counter resets.
    await _refresh_one_anime(
        db_session, anime, anime.media,
        _FakeScraper({media_mal_id: _payload(score=8.5)}),
    )
    assert anime.media[0].freshness.stable_check_count == 0


def test_advance_media_freshness_resets_when_airing():
    """A live media resets to 0 even with no field change so the next sweep
    still picks it via the airing tier (not the stabilizing one)."""
    media = Media(**media_kwargs(anime_id=1, mal_id=-1))
    media.freshness = MediaFreshness(
        last_checked_at=datetime.now(UTC) - timedelta(days=1),
        stable_check_count=9,
    )
    _advance_media_freshness(
        media, media_changed=False, is_media_airing=True,
        now=datetime.now(UTC),
    )
    assert media.freshness.stable_check_count == 0


@pytest.mark.asyncio
async def test_refresh_only_touches_due_media(db_session):
    """Media-level core win: only the media passed in `media_to_refresh`
    get a MAL call + freshness advance; stable siblings are left alone."""
    anime = await _build_anime_with_one_media(
        db_session, mal_id_a=-9030, mal_id_m=-9130,
        media_freshness=MediaFreshness(
            last_checked_at=datetime.now(UTC) - timedelta(days=1),
            stable_check_count=8,
        ),
        score=7.5, scored_by=1000, episodes=12, airing_status="Finished Airing",
        aired_to=date(2020, 6, 30),
    )
    # Add a stable sibling NOT in the due set. It stays out of the
    # eager-loaded anime.media collection (added after the build query), so
    # neither the refresh loop nor reclassify touches it.
    stale_ts = datetime.now(UTC) - timedelta(days=200)
    sibling = Media(**media_kwargs(anime_id=anime.id, mal_id=-9131))
    db_session.add(sibling)
    await db_session.flush()
    db_session.add(MediaFreshness(
        media_id=sibling.id, last_checked_at=stale_ts, stable_check_count=8,
    ))
    await db_session.flush()
    sibling_id = sibling.id

    scraper = _FakeScraper({-9130: _payload()})
    result = await _refresh_one_anime(db_session, anime, list(anime.media), scraper)

    # Only the due media was fetched; the sibling never hit the scraper.
    assert scraper.refresh_calls == [-9130]
    assert result.raw_payloads == {-9130: _payload()}
    # The sibling's freshness is untouched.
    sibling_fr = (await db_session.execute(
        select(MediaFreshness).where(MediaFreshness.media_id == sibling_id)
    )).scalars().first()
    assert sibling_fr.last_checked_at == stale_ts
    assert sibling_fr.stable_check_count == 8


# ---------------------------------------------------------------------------
# AnimeDAO.select_due_media_for_sweep (uses db_session)
#
# Media-level selection (v0.14.8): the tier atoms are direct predicates on
# the media row + its MediaFreshness sidecar. Stabilize threshold is 3
# (lowered from media-level 5 in v0.14.9); long-tail is 90 days (was 180).
# ---------------------------------------------------------------------------


async def _seed_anime(
    db_session, *, mal_id: int, last_checked_at: datetime | None,
    stable_check_count: int = 5, airing_status: str = "Finished Airing",
    aired_from: date | None = None, relation_type=None, **columns,
):
    """Insert anime + one media + a media_freshness row. Defaults avoid
    every tier (stable=5 so not stabilizing, last_checked=recent, finished,
    no recent main); each test overrides the field that triggers its tier.
    The media-level query reads MediaFreshness, so last_checked_at +
    stable_check_count land there (an AnimeFreshness row is added too for
    realism but the selection ignores it)."""
    from app.models.media import RelationType
    if relation_type is None:
        relation_type = RelationType.SideStory
    anime = Anime(mal_id=mal_id, title=f"A{mal_id}")
    db_session.add(anime)
    await db_session.flush()
    media = Media(**media_kwargs(
        anime_id=anime.id, mal_id=mal_id * 100,
        airing_status=airing_status,
        relation_type=relation_type,
        aired_from=aired_from, **columns,
    ))
    db_session.add(media)
    await db_session.flush()
    db_session.add(MediaFreshness(
        media_id=media.id,
        last_checked_at=last_checked_at,
        stable_check_count=stable_check_count,
    ))
    db_session.add(AnimeFreshness(
        anime_id=anime.id,
        last_checked_at=last_checked_at,
        stable_check_count=stable_check_count,
    ))
    await db_session.flush()
    return anime


async def _due_anime_order(db_session) -> list[int]:
    """The due list's anime ids in the order the cap reads them."""
    rows = await AnimeDAO().select_due_media_for_sweep(db_session, limit=1_000_000)
    return [m.anime_id for m in rows]


async def _select_due_ids(db_session) -> set[int]:
    # Large limit: after the v0.14.8 migration every pre-existing media
    # defaults to stable_check_count=0 (so all are "stabilizing"/due), and
    # the seeded recent rows sort last under the NULLS-FIRST ordering — a
    # small limit would cut them. The test catalog is well under this cap.
    rows = await AnimeDAO().select_due_media_for_sweep(db_session, limit=1_000_000)
    return {m.anime_id for m in rows}


@pytest.mark.asyncio
async def test_tier_currently_airing_always_selected(db_session):
    a = await _seed_anime(
        db_session, mal_id=-7001,
        last_checked_at=datetime.now(UTC) - timedelta(hours=1),
        stable_check_count=10, airing_status="Currently Airing",
    )
    assert a.id in await _select_due_ids(db_session)


@pytest.mark.asyncio
async def test_a_pending_delete_candidate_drops_a_media_off_the_airing_tier(db_session):
    """The airing tier carries no staleness term, so neither the 404 timestamp nor
    the stability counter can back a dead entry off it — a media MAL already 404'd
    would be re-selected, and re-404'd, every night. Seeded as Currently Airing
    precisely because that is the tier no clock reaches; a Finished Airing row would
    pass this under a plain staleness fix and prove nothing.

    Two boundaries, and each is a separate decision:
      - only tier 1 is gated, so the media drops to the 90-day window rather than
        out of the sweep, and a restored entry is still noticed;
      - only `pending` gates, so dismissing — which rules on deletion, not on
        scheduling — hands it straight back to the nightly tier.
    """
    from app.models.delete_candidate import DeleteCandidate, DeleteCandidateStatus

    a = await _seed_anime(
        db_session, mal_id=-7101,
        last_checked_at=datetime.now(UTC) - timedelta(hours=1),
        stable_check_count=10, airing_status="Currently Airing",
    )
    assert a.id in await _select_due_ids(db_session), "airing media start out due"

    media = (await db_session.execute(
        select(Media).where(Media.anime_id == a.id)
    )).scalars().one()
    candidate = DeleteCandidate(
        media_id=media.id, mal_id=media.mal_id, title=media.title,
        detected_by="sweep_404", status=DeleteCandidateStatus.pending,
    )
    db_session.add(candidate)
    await db_session.flush()
    assert a.id not in await _select_due_ids(db_session)

    # Still reachable by staleness: the back-off is nightly -> 90 days, not removal.
    freshness = (await db_session.execute(
        select(MediaFreshness).where(MediaFreshness.media_id == media.id)
    )).scalars().one()
    freshness.last_checked_at = datetime.now(UTC) - timedelta(days=120)
    await db_session.flush()
    assert a.id in await _select_due_ids(db_session), (
        "the long-tail tier must still reach it, or a restored entry never self-heals"
    )

    # And a ruling of "keep it" returns it to tier 1 even while fresh.
    freshness.last_checked_at = datetime.now(UTC) - timedelta(hours=1)
    candidate.status = DeleteCandidateStatus.dismissed
    await db_session.flush()
    assert a.id in await _select_due_ids(db_session), (
        "dismissing rules on deletion, not on scheduling"
    )


@pytest.mark.asyncio
async def test_tier_stable_under_threshold_selected(db_session):
    """Media-level stabilize threshold is 3: stable_check_count < 3 is
    selected, == 3 is not."""
    a_stable_2 = await _seed_anime(
        db_session, mal_id=-7002, stable_check_count=2,
        last_checked_at=datetime.now(UTC),
    )
    a_stable_3 = await _seed_anime(
        db_session, mal_id=-7003, stable_check_count=3,
        last_checked_at=datetime.now(UTC),
    )
    ids = await _select_due_ids(db_session)
    assert a_stable_2.id in ids
    assert a_stable_3.id not in ids


@pytest.mark.asyncio
async def test_tier_recent_main_weekly_selected(db_session):
    from app.models.media import RelationType
    recent_main = await _seed_anime(
        db_session, mal_id=-7004, stable_check_count=10,
        last_checked_at=datetime.now(UTC) - timedelta(days=8),
        relation_type=RelationType.Main,
        aired_from=date.today() - timedelta(days=730),  # 2y ago
    )
    assert recent_main.id in await _select_due_ids(db_session)


@pytest.mark.asyncio
async def test_tier_old_main_excluded_from_weekly(db_session):
    """Main media aired 7y ago + last_checked 8d ago + stable=10 + no
    airing → falls outside tiers 1, 2, 3, AND 4 (4 fires only when
    last_checked > 90 days). Should NOT be selected this run."""
    from app.models.media import RelationType
    old_main = await _seed_anime(
        db_session, mal_id=-7005, stable_check_count=10,
        last_checked_at=datetime.now(UTC) - timedelta(days=8),
        relation_type=RelationType.Main,
        aired_from=date.today() - timedelta(days=365 * 7),
    )
    assert old_main.id not in await _select_due_ids(db_session)


@pytest.mark.asyncio
async def test_tier_long_tail_selected(db_session):
    """Long-tail net is 90 days for anything inside the archival age: a media
    100d stale (just over) is due, while one 80d stale (just under, no other
    tier) is not. Dated 2y back so both sit in the 90-day cohort — the undated
    and archival cohorts have their own tests."""
    now = datetime.now(UTC)
    two_years = date.today() - timedelta(days=730)
    due = await _seed_anime(
        db_session, mal_id=-7006, stable_check_count=10,
        last_checked_at=now - timedelta(days=100), aired_from=two_years,
    )
    not_yet = await _seed_anime(
        db_session, mal_id=-7016, stable_check_count=10,
        last_checked_at=now - timedelta(days=80), aired_from=two_years,
    )
    ids = await _select_due_ids(db_session)
    assert due.id in ids
    assert not_yet.id not in ids


@pytest.mark.asyncio
async def test_tier_archival_waits_for_the_180_day_net(db_session):
    """A media that premiered over SWEEP_ARCHIVAL_AGE_YEARS ago is compared
    against the 180-day window, not the 90-day one — so a 100d-stale archival
    row is NOT due while a 200d-stale one is. One MAL gives only a year is as old."""
    now = datetime.now(UTC)
    twelve_years = date.today() - timedelta(days=365 * 12)
    not_yet = await _seed_anime(
        db_session, mal_id=-7020, stable_check_count=10,
        last_checked_at=now - timedelta(days=100), aired_from=twelve_years,
    )
    due = await _seed_anime(
        db_session, mal_id=-7021, stable_check_count=10,
        last_checked_at=now - timedelta(days=200), aired_from=twelve_years,
    )
    before = await AnimeDAO().count_by_sweep_tier_priority(db_session)
    by_year = await _seed_anime(
        db_session, mal_id=-7044, stable_check_count=10,
        last_checked_at=now - timedelta(days=100), anime_season_year=twelve_years.year,
    )
    ids = await _select_due_ids(db_session)
    assert not_yet.id not in ids
    assert due.id in ids
    assert by_year.id not in ids
    after = await AnimeDAO().count_by_sweep_tier_priority(db_session)
    assert after["archival_cycle"] == before["archival_cycle"] + 1


@pytest.mark.asyncio
async def test_tier_undated_media_stays_on_ninety_day_net(db_session):
    """A media with not even a year must keep the 90-day cadence.

    An undated row fails the archival `WHEN` and lands on the `ELSE`, which is what
    makes the single-atom window NULL-correct with no guard. The invariant: no row may
    fall out of the long tail entirely — under a two-branch rewrite `premiere_day <
    cutoff` is NULL and so is its negation, so both branches would reject it."""
    undated = await _seed_anime(
        db_session, mal_id=-7022, stable_check_count=10,
        last_checked_at=datetime.now(UTC) - timedelta(days=100),
        aired_from=None,
    )
    assert undated.id in await _select_due_ids(db_session)


@pytest.mark.asyncio
async def test_an_unaired_media_past_its_premiere_checks_weekly(db_session):
    """A side story MAL still lists as not yet aired after its premiere date — a slipped
    date, or a release MAL hasn't caught up on — joins the weekly cycle instead of waiting
    out the 90-day net. One premiering ahead stays off it, and so does one past the weekly
    window, a stub nobody updates."""
    now = datetime.now(UTC)
    passed = date.today() - timedelta(days=10)

    async def unaired(mal_id: int, *, checked_days_ago: int, premiere: date):
        return await _seed_anime(
            db_session, mal_id=mal_id, stable_check_count=10, airing_status="Not yet aired",
            last_checked_at=now - timedelta(days=checked_days_ago), aired_from=premiere,
        )

    due = await unaired(-7023, checked_days_ago=8, premiere=passed)
    checked = await unaired(-7024, checked_days_ago=2, premiere=passed)
    ahead = await unaired(-7025, checked_days_ago=8, premiere=date.today() + timedelta(days=10))
    shelved = await unaired(-7026, checked_days_ago=8, premiere=date.today() - timedelta(days=365 * 4))
    ids = await _select_due_ids(db_session)
    assert due.id in ids
    assert checked.id not in ids
    assert ahead.id not in ids
    assert shelved.id not in ids


@pytest.mark.asyncio
async def test_a_bare_year_is_checked_as_its_january_first(db_session):
    """MAL gives some premieres only as a year. A main one stays on the weekly cycle, where its
    real date is found, and a side story joins once the year has begun."""
    from app.models.media import RelationType
    this_year = date.today().year

    async def bare(mal_id: int, year: int, relation_type: RelationType):
        return await _seed_anime(
            db_session, mal_id=mal_id, stable_check_count=10, airing_status="Not yet aired",
            last_checked_at=datetime.now(UTC) - timedelta(days=8), relation_type=relation_type,
            anime_season_year=year,
        )

    main = await bare(-7041, this_year + 1, RelationType.Main)
    begun = await bare(-7042, this_year, RelationType.SideStory)
    ahead = await bare(-7043, this_year + 1, RelationType.SideStory)
    ids = await _select_due_ids(db_session)
    assert main.id in ids
    assert begun.id in ids
    assert ahead.id not in ids


@pytest.mark.asyncio
async def test_the_airing_tier_leads_the_due_list(db_session):
    """The cap keeps the head of the due list, so a media's place in it decides whether
    the cap reaches it. An airing media checked yesterday sits ahead of a long-tail one 100
    days stale, which oldest-first alone would put first."""
    now = datetime.now(UTC)
    airing = await _seed_anime(
        db_session, mal_id=-7030, stable_check_count=10, airing_status="Currently Airing",
        last_checked_at=now - timedelta(days=1),
    )
    stale = await _seed_anime(
        db_session, mal_id=-7031, stable_check_count=10, last_checked_at=now - timedelta(days=100),
        aired_from=date.today() - timedelta(days=730),
    )
    due = await _due_anime_order(db_session)
    assert due.index(airing.id) < due.index(stale.id)


@pytest.mark.asyncio
async def test_an_airing_media_awaiting_deletion_gets_no_head_start(db_session):
    """The lead is the airing tier itself, curation gate included: an airing media awaiting
    a delete decision is due only through the long tail, so it waits behind a staler
    long-tail media rather than jumping the cap as airing."""
    now = datetime.now(UTC)
    gated = await _seed_anime(
        db_session, mal_id=-7032, stable_check_count=10, airing_status="Currently Airing",
        last_checked_at=now - timedelta(days=100),
    )
    stale = await _seed_anime(
        db_session, mal_id=-7033, stable_check_count=10, last_checked_at=now - timedelta(days=120),
        aired_from=date.today() - timedelta(days=730),
    )
    media = (await db_session.execute(select(Media).where(Media.anime_id == gated.id))).scalars().one()
    assert await raise_sweep_404_candidate(db_session, media)
    await db_session.flush()
    due = await _due_anime_order(db_session)
    assert due.index(stale.id) < due.index(gated.id)


# Tier-count cards now return the 4 int totals + a nested `stabilizing_by_check`
# breakdown, so the old `{k: after[k] - baseline[k] for k in after}` /
# `sum(after.values())` shortcuts no longer work. These helpers isolate the
# int buckets and diff the breakdown separately.
# The DAO's own tuple — a hand-copied literal here is how a 6th tier gets missed.
_TIER_BUCKETS = AnimeDAO._TIER_BUCKETS


def _tier_total(counts: dict) -> int:
    return sum(counts[k] for k in _TIER_BUCKETS)


def _tier_delta(after: dict, baseline: dict) -> dict[str, int]:
    """Per-bucket change between two tier snapshots. Delta-based assertions are
    the file's convention — they isolate seeded rows from the dev DB's real
    catalogue, so bucket attribution can be exact rather than floor-only."""
    return {k: after[k] - baseline.get(k, 0) for k in _TIER_BUCKETS}


def _breakdown_delta(after: dict, baseline: dict) -> dict[int, int]:
    base = baseline["stabilizing_by_check"]
    return {n: c - base.get(n, 0) for n, c in after["stabilizing_by_check"].items()}


@pytest.mark.asyncio
async def test_count_by_sweep_tier_priority_buckets_each_anime_once(db_session):
    """5 mutually-exclusive cycle-MEMBERSHIP buckets in priority cascade:
    airing_now > stabilizing > weekly_cycle > archival_cycle > long_cycle. An
    airing anime that is also stabilizing counts under `airing_now`. Sum equals
    total anime count.

    Delta-based assertions (baseline → after) isolate the seeded rows
    from any pre-existing anime in the test DB so the bucket attribution
    can be exact, not floor-only.

    Regression guard: a recent-main anime checked just an hour ago
    (recently swept, NOT overdue) must still count under `weekly_cycle`.
    Under the old membership+due-ness conflation it fell to
    `not_currently_due`, which hid most of the weekly catalog under the
    long-tail bucket right after every sweep.
    """
    from app.models.media import RelationType
    now = datetime.now(UTC)
    today = date.today()
    baseline = await AnimeDAO().count_by_sweep_tier_priority(db_session)

    await _seed_anime(  # airing wins over stable<3 -> airing_now
        db_session, mal_id=-7101, stable_check_count=1,
        airing_status="Currently Airing", last_checked_at=now,
    )
    await _seed_anime(  # stable<3, not airing -> stabilizing
        db_session, mal_id=-7102, stable_check_count=2, last_checked_at=now,
    )
    await _seed_anime(  # recent main, OVERDUE (8d) -> weekly_cycle
        db_session, mal_id=-7103, stable_check_count=10,
        last_checked_at=now - timedelta(days=8),
        relation_type=RelationType.Main,
        aired_from=today - timedelta(days=365),
    )
    await _seed_anime(  # recent main, RECENTLY SWEPT (1h) -> weekly_cycle
        db_session, mal_id=-7104, stable_check_count=10,
        last_checked_at=now - timedelta(hours=1),
        relation_type=RelationType.Main,
        aired_from=today - timedelta(days=365),
    )
    await _seed_anime(  # no recent main, recently checked -> long_cycle
        db_session, mal_id=-7105, stable_check_count=10,
        last_checked_at=now - timedelta(hours=1),
    )
    await _seed_anime(  # no recent main, 200d stale -> long_cycle
        db_session, mal_id=-7106, stable_check_count=10,
        last_checked_at=now - timedelta(days=200),
    )
    await _seed_anime(  # every media premiered 12y ago -> archival_cycle
        db_session, mal_id=-7107, stable_check_count=10,
        last_checked_at=now - timedelta(hours=1),
        aired_from=today - timedelta(days=365 * 12),
    )
    await db_session.flush()

    after = await AnimeDAO().count_by_sweep_tier_priority(db_session)
    delta = _tier_delta(after, baseline)
    assert delta == {
        "airing_now": 1,
        "stabilizing": 1,
        "weekly_cycle": 2,   # both recent-main rows, incl. the recently-swept one
        "long_cycle": 2,
        "archival_cycle": 1,
    }
    # -7102 (stable=2, not airing) is the only new stabilizing anime, so the
    # per-check breakdown attributes it to check-count 2 (its lone member).
    assert _breakdown_delta(after, baseline) == {0: 0, 1: 0, 2: 1}
    total_anime = (await db_session.execute(
        select(func.count(Anime.id))
    )).scalar_one()
    assert _tier_total(after) == total_anime


@pytest.mark.asyncio
async def test_anime_tier_is_media_rollup_not_anime_probe_counter(db_session):
    """Regression for the v0.14.8 inconsistency: the anime count card must
    roll up MEDIA tiers, not read the anime probe counter. An anime with a
    high AnimeFreshness.stable_check_count (probe-stable) + a recent main but
    whose media is still media-stabilizing (stable < 3) must count under
    `stabilizing`, NOT `weekly_cycle` — otherwise the anime card disagrees
    with the media card (anime weekly_cycle while all media stabilizing)."""
    from app.models.media import RelationType
    now = datetime.now(UTC)
    today = date.today()
    baseline = await AnimeDAO().count_by_sweep_tier_priority(db_session)

    anime = Anime(mal_id=-7301, title="A-7301")
    db_session.add(anime)
    await db_session.flush()
    media = Media(**media_kwargs(
        anime_id=anime.id, mal_id=-730100,
        relation_type=RelationType.Main, aired_from=today - timedelta(days=365),
    ))
    db_session.add(media)
    await db_session.flush()
    # Media still stabilizing (stable=0), but the anime probe counter is high.
    db_session.add(MediaFreshness(media_id=media.id, last_checked_at=now, stable_check_count=0))
    db_session.add(AnimeFreshness(anime_id=anime.id, last_checked_at=now, stable_check_count=10))
    await db_session.flush()

    after = await AnimeDAO().count_by_sweep_tier_priority(db_session)
    delta = _tier_delta(after, baseline)
    assert delta == {
        "airing_now": 0, "stabilizing": 1, "weekly_cycle": 0,
        "long_cycle": 0, "archival_cycle": 0,
    }
    # The lone media sits at stable_check_count=0 → breakdown attributes the
    # anime to check-count 0 (its least-settled — and only — member).
    assert _breakdown_delta(after, baseline) == {0: 1, 1: 0, 2: 0}


@pytest.mark.asyncio
async def test_tier_handles_missing_sidecar(db_session):
    """A media without a media_freshness row reads COALESCE(stable, 0) = 0,
    which is < 3 → the stabilizing tier selects it. _seed_anime always
    creates a sidecar, so build a bare media here."""
    anime = Anime(mal_id=-7007, title="A-7007")
    db_session.add(anime)
    await db_session.flush()
    db_session.add(Media(**media_kwargs(anime_id=anime.id, mal_id=-7007 * 100)))
    await db_session.flush()
    assert anime.id in await _select_due_ids(db_session)


@pytest.mark.asyncio
async def test_media_less_anime_falls_through_to_long_cycle(db_session):
    """An anime with NO media at all must land in `long_cycle`, and must still
    be counted exactly once so the buckets keep summing to the catalogue total.

    This is the sharp edge of the per-anime facts roll-up: the anime grain reads
    its atoms from a media-grouped aggregate LEFT JOINed to `Anime`, so a
    media-less anime has no row there and every atom reads NULL. Every `WHEN` in
    the cascade is then not-true and it drops to the `else_`. Coalescing
    `min_stable` to 0 on the way out of that join — which looks like defensive
    tidying — would instead match the `stabilizing_0` branch and silently
    reclassify it.

    (The `coalesce` INSIDE the aggregate is the unrelated, correct case of a
    media with no freshness sidecar — covered by the test above.)
    """
    baseline = await AnimeDAO().count_by_sweep_tier_priority(db_session)

    db_session.add(Anime(mal_id=-7008, title="A-7008-no-media"))
    await db_session.flush()

    after = await AnimeDAO().count_by_sweep_tier_priority(db_session)
    delta = _tier_delta(after, baseline)
    assert delta == {
        "airing_now": 0, "stabilizing": 0, "weekly_cycle": 0,
        "long_cycle": 1, "archival_cycle": 0,
    }
    # Not attributed to any stabilize check-count — the give-away that a
    # coalesce leaked in would be a +1 under check 0.
    assert _breakdown_delta(after, baseline) == {0: 0, 1: 0, 2: 0}

    total_anime = (await db_session.execute(select(func.count(Anime.id)))).scalar_one()
    assert _tier_total(after) == total_anime


@pytest.mark.asyncio
async def test_count_media_by_sweep_tier_priority_buckets_each_media_once(db_session):
    """Media-level membership cascade: airing_now > stabilizing (stable<3) >
    weekly_cycle (recent main, or unaired past its premiere) > archival_cycle
    (premiered >10y ago) > long_cycle. Sum equals total media count. Delta-based
    so pre-existing rows don't skew bucket attribution."""
    from app.models.media import RelationType
    now = datetime.now(UTC)
    today = date.today()
    baseline = await AnimeDAO().count_media_by_sweep_tier_priority(db_session)

    await _seed_anime(  # airing wins over stable<3 -> airing_now
        db_session, mal_id=-7201, stable_check_count=1,
        airing_status="Currently Airing", last_checked_at=now,
    )
    await _seed_anime(  # stable<3, not airing -> stabilizing
        db_session, mal_id=-7202, stable_check_count=2, last_checked_at=now,
    )
    await _seed_anime(  # recent main, stable -> weekly_cycle
        db_session, mal_id=-7203, stable_check_count=10,
        last_checked_at=now - timedelta(hours=1),
        relation_type=RelationType.Main, aired_from=today - timedelta(days=365),
    )
    await _seed_anime(  # side story unaired past its premiere -> weekly_cycle
        db_session, mal_id=-7206, stable_check_count=10, last_checked_at=now,
        airing_status="Not yet aired", aired_from=today - timedelta(days=10),
    )
    await _seed_anime(  # no recent main, stable, undated -> long_cycle
        db_session, mal_id=-7204, stable_check_count=10, last_checked_at=now,
    )
    await _seed_anime(  # premiered 12y ago -> archival_cycle
        db_session, mal_id=-7205, stable_check_count=10, last_checked_at=now,
        aired_from=today - timedelta(days=365 * 12),
    )
    await db_session.flush()

    after = await AnimeDAO().count_media_by_sweep_tier_priority(db_session)
    delta = _tier_delta(after, baseline)
    assert delta == {
        "airing_now": 1,
        "stabilizing": 1,
        "weekly_cycle": 2,
        "long_cycle": 1,
        "archival_cycle": 1,
    }
    # The lone stabilizing media (-7202) sits at stable_check_count=2.
    assert _breakdown_delta(after, baseline) == {0: 0, 1: 0, 2: 1}
    total_media = (await db_session.execute(
        select(func.count(Media.id))
    )).scalar_one()
    assert _tier_total(after) == total_media


@pytest.mark.asyncio
async def test_stabilizing_breakdown_anime_uses_least_settled_member(db_session):
    """The stabilizing total splits per check count. At the media grain each
    media counts at its own stable_check_count; at the anime grain the anime
    is attributed to its LEAST-settled member (the MIN), so an anime with
    media at counts 1 and 2 lands in the anime breakdown's check-1 bucket."""
    now = datetime.now(UTC)
    anime_base = await AnimeDAO().count_by_sweep_tier_priority(db_session)
    media_base = await AnimeDAO().count_media_by_sweep_tier_priority(db_session)

    anime = Anime(mal_id=-7401, title="A-7401")
    db_session.add(anime)
    await db_session.flush()
    for mal, stable in ((-740101, 1), (-740102, 2)):
        m = Media(**media_kwargs(anime_id=anime.id, mal_id=mal))
        db_session.add(m)
        await db_session.flush()
        db_session.add(
            MediaFreshness(media_id=m.id, last_checked_at=now, stable_check_count=stable)
        )
    await db_session.flush()

    anime_after = await AnimeDAO().count_by_sweep_tier_priority(db_session)
    media_after = await AnimeDAO().count_media_by_sweep_tier_priority(db_session)

    # One new stabilizing anime, attributed to its MIN member (check 1).
    assert anime_after["stabilizing"] - anime_base["stabilizing"] == 1
    assert _breakdown_delta(anime_after, anime_base) == {0: 0, 1: 1, 2: 0}
    # Both members count individually at the media grain (check 1 and check 2).
    assert media_after["stabilizing"] - media_base["stabilizing"] == 2
    assert _breakdown_delta(media_after, media_base) == {0: 0, 1: 1, 2: 1}


# ---------------------------------------------------------------------------
# update_sweep_dispatcher (per-anime commit isolation)
#
# Uses real sessions + explicit cleanup because the dispatcher commits per
# anime, which terminates the connection-bound outer-rollback fixture.
# ---------------------------------------------------------------------------


class _RecordingProgressReporter:
    """Captures the latest items_total / items_done so a test can assert the
    progress contract (media-grained in v0.14.8)."""

    last_items_total: int | None = None
    last_items_done: int | None = None

    def __init__(self, *_args, **_kwargs):
        pass

    async def update(self, *, items_total=None, items_done=None, **_kwargs):
        if items_total is not None:
            type(self).last_items_total = items_total
        if items_done is not None:
            type(self).last_items_done = items_done


@pytest.fixture(autouse=True)
def _placements(monkeypatch) -> list:
    """Galaxy placement at sweep end, stubbed for every test and recording its calls.

    Like the low-signal pass below it is catalogue-wide — every anime with no star,
    which on a developer's database with a map includes each test's seeded anime — and it
    would spawn a placing child per sweep test. `test_sweep_end_places_new_anime` pins
    the call itself."""
    calls: list = []

    async def place(session):
        calls.append(session)
        return 0

    monkeypatch.setattr(galaxy_service, "place_unplaced", place)
    return calls


@pytest.fixture(autouse=True)
async def _clean_delete_candidates():
    """Remove every delete_candidates row a test created.

    Autouse, and not opt-in like `tracked_anime`, because the rows are not all
    the test's own doing: the dispatcher's low-signal pass runs catalogue-wide
    at sweep end, so it ignores the patched `select_due_media_for_sweep` and
    raises candidates against whatever REAL anime the developer's DB holds.
    Every other write in this module is scoped to the test's synthetic rows.

    Deleting by id-watermark rather than by mal_id because the pass picks its
    own targets — the test cannot enumerate them up front. `tracked_anime`
    can't cover it either: `delete_candidates.media_id` is ON DELETE SET NULL
    by design, so the row deliberately OUTLIVES the anime cascade.
    """
    async with async_session_maker() as s:
        high_water = (
            await s.execute(select(func.coalesce(func.max(DeleteCandidate.id), 0)))
        ).scalar_one()
    yield
    async with async_session_maker() as s:
        await s.execute(delete(DeleteCandidate).where(DeleteCandidate.id > high_water))
        await s.commit()


@pytest.fixture
async def tracked_anime():
    """Yields a list to which tests append anime ids; teardown deletes
    those rows so the table is clean for the next test. Mirrors
    test_job_worker.py's tracked_jobs fixture."""
    ids: list[int] = []
    yield ids
    if ids:
        async with async_session_maker() as s:
            # Cascade deletes media + freshness via FK CASCADE.
            await s.execute(delete(Anime).where(Anime.id.in_(ids)))
            await s.commit()


async def _real_seed(
    *, mal_id: int, last_checked_at: datetime | None,
    stable_check_count: int = 0, airing_status: str = "Finished Airing",
    score: float = 7.5, scored_by: int = 1000, episodes: int = 12,
    aired_to: datetime | None = datetime(2020, 6, 30, tzinfo=UTC),
) -> int:
    """Insert anime + media + freshness via a real committed session.
    Defaults align with `_payload()` so a same-payload refresh produces
    no diff. Returns anime.id."""
    async with async_session_maker() as s:
        anime = Anime(mal_id=mal_id, title=f"A{mal_id}")
        s.add(anime)
        await s.flush()
        media = Media(**media_kwargs(
            anime_id=anime.id, mal_id=mal_id * 100,
            airing_status=airing_status,
            score=score, scored_by=scored_by, episodes=episodes, aired_to=aired_to,
        ))
        s.add(media)
        await s.flush()
        s.add(MediaFreshness(media_id=media.id, last_checked_at=last_checked_at))
        s.add(AnimeFreshness(
            anime_id=anime.id,
            last_checked_at=last_checked_at,
            stable_check_count=stable_check_count,
        ))
        await s.commit()
        return anime.id


def _patch_select_due(monkeypatch, anime_ids: list[int]) -> None:
    """Replace AnimeDAO.select_due_media_for_sweep with a function that
    returns all media under the test's anime ids (in anime-id order).
    Without this, the dispatcher would pick up unrelated rows left in the
    test DB by other tests and try to refresh them through our fake
    scraper, KeyError'ing on unrecognized mal_ids and side-effect-mutating
    real rows. The eager-load shape mirrors the real media query
    (Media + parent Anime + the parent's full media set) so the dispatcher's
    group-by-anime + reclassify + probe paths don't trip lazy="raise"."""
    media_child_loads = (
        selectinload(Media.freshness),
        selectinload(Media.relation_edges),
        selectinload(Media.media_genre).selectinload(MediaGenre.genre),
        selectinload(Media.media_studio).selectinload(MediaStudio.studio),
    )

    async def fake_select(self, db, limit):
        result = await db.execute(
            select(Media)
            .join(Anime, Media.anime_id == Anime.id)
            .where(Anime.id.in_(anime_ids))
            .order_by(Anime.id.asc(), Media.id.asc())
            .options(
                *media_child_loads,
                selectinload(Media.anime).options(
                    selectinload(Anime.freshness),
                    selectinload(Anime.media).options(*media_child_loads),
                ),
            )
        )
        return list(result.scalars().all())

    monkeypatch.setattr(AnimeDAO, "select_due_media_for_sweep", fake_select)


def _returning(value):
    """A stand-in for an async dependency the test wants neutralised, not
    observed — hence a plain stub rather than an AsyncMock."""
    async def _stub(*_args, **_kwargs):
        return value
    return _stub


async def _run_dispatcher_harness(
    monkeypatch,
    fake_scraper,
    anime_ids: list[int],
    *,
    patch_probe: bool = False,
    job_id: int = 999,
    low_signal_raises: int = 0,
):
    """Bundles the four monkeypatches the per-test dispatcher setup blocks
    duplicate (MalScraper factory, ProgressReporter, AnimeDAO selection,
    optional probe pipeline) and runs `update_sweep_dispatcher` against
    a fresh session with a synthetic FakeJob.

    Returns `(summary, attach_calls, recompute_calls)` — the latter two
    are the lists populated by `_patch_probe_pipeline` when patch_probe=True
    (None otherwise) so tests can assert on attach/recompute call counts.

    `low_signal_raises` stubs the end-of-sweep low-signal detection. Unlike
    every other write in a sweep, that pass is catalogue-wide — it ignores the
    patched `select_due_media_for_sweep` and runs against whatever the
    developer's DB happens to hold, so a real call makes
    `counters.delete_candidates_raised` depend on the local catalogue and lands
    rows for anime no test owns. Stubbed to 0 by default; pass a number to
    simulate the pass finding some.
    """
    monkeypatch.setattr(
        "app.services.delete_candidate_service.detect_low_signal_candidates",
        _returning(low_signal_raises),
    )
    monkeypatch.setattr(
        "app.services.scrape_dispatcher.MalScraper", lambda: fake_scraper,
    )
    monkeypatch.setattr(
        "app.services.scrape_dispatcher.ProgressReporter", NoopProgressReporter,
    )
    _patch_select_due(monkeypatch, anime_ids)
    attach_calls = recompute_calls = None
    if patch_probe:
        attach_calls, recompute_calls = _patch_probe_pipeline(monkeypatch)

    async with async_session_maker() as session:
        job = fake_job(job_id=job_id)
        summary = await update_sweep_dispatcher(session, job)

    return summary, attach_calls, recompute_calls


@pytest.mark.asyncio
async def test_dispatcher_returns_summary(tracked_anime, monkeypatch):
    a1_id = await _real_seed(
        mal_id=-8001, last_checked_at=datetime.now(UTC) - timedelta(days=10),
    )
    a2_id = await _real_seed(
        mal_id=-8002, last_checked_at=datetime.now(UTC) - timedelta(days=10),
    )
    tracked_anime.extend([a1_id, a2_id])

    payloads = {
        -8001 * 100: _payload(),                  # no diff → counter +1
        -8002 * 100: _payload(score=9.9),         # diff → counter reset
    }
    fake = _FakeScraper(payloads)
    summary, _, _ = await _run_dispatcher_harness(
        monkeypatch, fake, [a1_id, a2_id],
    )

    assert summary["counters"]["media_refreshed"] == 2
    assert summary["counters"]["anime_touched"] == 2
    assert summary["counters"]["media_with_dynamic_changes"] == 1
    assert sorted(fake.refresh_calls) == sorted([-8001 * 100, -8002 * 100])


@pytest.mark.parametrize("fails", [False, True])
async def test_sweep_end_places_new_anime(tracked_anime, monkeypatch, _placements, fails):
    """Once per sweep, after the catalogue work; a failure delays the new stars, never
    fails the sweep."""
    a_id = await _real_seed(mal_id=-8021, last_checked_at=datetime.now(UTC) - timedelta(days=10))
    tracked_anime.append(a_id)
    if fails:
        async def place(_session):
            _placements.append(_session)
            raise RuntimeError("placement died")

        monkeypatch.setattr(galaxy_service, "place_unplaced", place)

    summary, _, _ = await _run_dispatcher_harness(monkeypatch, _FakeScraper({-8021 * 100: _payload()}), [a_id])

    assert len(_placements) == 1
    assert summary["counters"]["media_refreshed"] == 1


@pytest.mark.asyncio
async def test_dispatcher_reports_unmapped_mal_codes(tracked_anime, monkeypatch):
    """An unmapped MAL code is stored as None, so it is no change — yet each media
    carrying one still gets a `media_changes` row naming it, and the sweep-level
    aggregate reports it once for two media sending the same code.

    `_FakeScraper.extract_information` is the identity, so the raw `source` key
    rides along with the payload's already-translated keys."""
    a1_id = await _real_seed(
        mal_id=-8011, last_checked_at=datetime.now(UTC) - timedelta(days=10),
    )
    a2_id = await _real_seed(
        mal_id=-8012, last_checked_at=datetime.now(UTC) - timedelta(days=10),
    )
    tracked_anime.extend([a1_id, a2_id])

    payloads = {
        -8011 * 100: {**_payload(), "source": "web_comic"},
        -8012 * 100: {**_payload(), "source": "web_comic"},
    }
    summary, _, _ = await _run_dispatcher_harness(
        monkeypatch, _FakeScraper(payloads), [a1_id, a2_id],
    )

    assert [entry["unknown_mal_values"] for entry in summary["media_changes"]] == [
        [{"field": "original_source", "old": None, "new": "web_comic"}],
    ] * 2
    assert summary["unknown_mal_values"] == ["original_source: web_comic"]


@pytest.mark.asyncio
async def test_dispatcher_progress_is_media_grained(tracked_anime, monkeypatch):
    """items_total is the due-media count, NOT the anime count (v0.14.8). One
    anime with two due media must report items_total=2 (media) and
    media_refreshed=2 with anime_touched=1."""
    m1, m2 = -8201 * 100, -8201 * 100 + 1
    async with async_session_maker() as s:
        anime = Anime(mal_id=-8201, title="A-8201")
        s.add(anime)
        await s.flush()
        old = datetime.now(UTC) - timedelta(days=10)
        for mid in (m1, m2):
            media = Media(**media_kwargs(anime_id=anime.id, mal_id=mid))
            s.add(media)
            await s.flush()
            s.add(MediaFreshness(media_id=media.id, last_checked_at=old))
        s.add(AnimeFreshness(anime_id=anime.id, last_checked_at=old, stable_check_count=0))
        await s.commit()
        a_id = anime.id
    tracked_anime.append(a_id)

    _RecordingProgressReporter.last_items_total = None
    _RecordingProgressReporter.last_items_done = None
    fake = _FakeScraper({m1: _payload(), m2: _payload()})
    monkeypatch.setattr("app.services.scrape_dispatcher.MalScraper", lambda: fake)
    monkeypatch.setattr(
        "app.services.scrape_dispatcher.ProgressReporter", _RecordingProgressReporter,
    )
    _patch_select_due(monkeypatch, [a_id])

    async with async_session_maker() as session:
        summary = await update_sweep_dispatcher(session, type("J", (), {"id": 8201})())

    assert _RecordingProgressReporter.last_items_total == 2  # media, not 1 anime
    assert _RecordingProgressReporter.last_items_done == 2
    assert summary["counters"]["media_refreshed"] == 2
    assert summary["counters"]["anime_touched"] == 1
    assert sorted(fake.refresh_calls) == sorted([m1, m2])


@pytest.mark.asyncio
async def test_dispatcher_records_v2_media_diff(tracked_anime, monkeypatch):
    """v2 result_summary surfaces per-media old → new for every changed
    field so the admin detail page can render concrete deltas — the
    point of the whole observability rework."""
    a_id = await _real_seed(
        mal_id=-8050, last_checked_at=datetime.now(UTC) - timedelta(days=10),
    )
    tracked_anime.append(a_id)
    payloads = {-8050 * 100: _payload(score=9.9, scored_by=1500, episodes=24)}
    fake = _FakeScraper(payloads)
    summary, _, _ = await _run_dispatcher_harness(
        monkeypatch, fake, [a_id], job_id=8050,
    )

    assert summary["counters"]["media_with_dynamic_changes"] == 1
    entries = summary["media_changes"]
    assert len(entries) == 1
    entry = entries[0]
    assert entry["anime_id"] == a_id
    fields = {d["field"]: (d["old"], d["new"]) for d in entry["dynamic"]}
    assert fields["score"][1] == 9.9
    assert fields["scored_by"][1] == 1500
    assert fields["episodes"][1] == 24


@pytest.mark.asyncio
async def test_dispatcher_isolates_failures_per_anime(tracked_anime, monkeypatch):
    """Anime #2 raises mid-refresh; #1 and #3 must still commit. The
    refreshed count is 2, not 0 or 3, and #2's last_checked_at stays at
    its old value."""
    old = datetime.now(UTC) - timedelta(days=10)
    a1_id = await _real_seed(mal_id=-8101, last_checked_at=old)
    a2_id = await _real_seed(mal_id=-8102, last_checked_at=old)
    a3_id = await _real_seed(mal_id=-8103, last_checked_at=old)
    tracked_anime.extend([a1_id, a2_id, a3_id])

    payloads = {
        -8101 * 100: _payload(),
        -8102 * 100: _payload(),
        -8103 * 100: _payload(),
    }
    fake = _FakeScraper(payloads, error_for_mal_id=-8102 * 100)
    summary, _, _ = await _run_dispatcher_harness(
        monkeypatch, fake, [a1_id, a2_id, a3_id], job_id=998,
    )

    assert summary["counters"]["media_refreshed"] == 2
    assert summary["counters"]["anime_touched"] == 2

    # The skipped anime is counted + recorded (v4) so the sweep doesn't
    # read as fully clean when it silently dropped a third of its work.
    assert summary["counters"]["step1_failed"] == 1
    failures = summary["step1_failures"]
    assert len(failures) == 1
    failure = failures[0]
    assert failure["title"]
    assert failure["anime_uuid"]
    assert "simulated MAL failure" in failure["error_message"]
    # RuntimeError isn't an httpx/transient type, so it's uncategorized.
    assert failure["error_category"] is None

    # Verify a2's last_checked_at didn't advance (still at the seeded
    # value, modulo asyncpg precision); a1/a3's did.
    async with async_session_maker() as s:
        result = await s.execute(
            select(Anime).where(Anime.id.in_([a1_id, a2_id, a3_id]))
            .options(selectinload(Anime.freshness))
        )
        anime_by_id = {a.id: a for a in result.scalars().all()}
    assert anime_by_id[a1_id].freshness.last_checked_at > old
    assert anime_by_id[a3_id].freshness.last_checked_at > old
    # a2's freshness unchanged (stays at seeded value).
    assert anime_by_id[a2_id].freshness.last_checked_at == old


@pytest.mark.asyncio
async def test_404_raises_a_delete_candidate_and_backs_the_row_off(
    tracked_anime, monkeypatch,
):
    """MAL deleted this entry. Two things have to happen: a candidate is raised
    for an admin to review, AND the media's freshness clock is stamped.

    Without the stamp `last_checked_at` never moves and the row stays
    permanently past its due window — re-checking every single night forever.

    A 404 is NOT a refresh failure: the anime's refresh succeeds around it, so
    `step1_failed` stays 0 and the entry surfaces in `gone_upstream` instead.
    """
    a_id = await _real_seed(
        mal_id=-8500,
        last_checked_at=datetime.now(UTC) - timedelta(days=30),
        stable_check_count=3,
    )
    tracked_anime.append(a_id)
    fake = _FakeScraper({}, error_404_for_mal_ids={-8500 * 100})

    summary, _, _ = await _run_dispatcher_harness(
        monkeypatch, fake, [a_id], job_id=8500,
    )

    assert summary["counters"]["step1_failed"] == 0
    assert summary["step1_failures"] == []
    assert summary["counters"]["delete_candidates_raised"] == 1
    # The entry carries the media identity so the detail page can list which
    # entries died without a round trip back to /media.
    gone = summary["gone_upstream"][0]
    assert gone["media_mal_id"] == -8500 * 100
    assert gone["candidate_raised"] is True
    assert gone["anime_uuid"] and gone["media_uuid"]
    # Nothing was refreshed — the one due media is dead, so the anime doesn't
    # count as touched either.
    assert summary["counters"]["media_refreshed"] == 0
    assert summary["counters"]["anime_touched"] == 0
    # The probe still runs and still SUCCEEDS. It seeds off `anime.media`, so
    # the dead media stays a seed until an admin acts on the candidate — long
    # after the 404 itself stops being news. The seed handler has to absorb
    # that, or every later sweep touching this anime fails its probe and leaves
    # AnimeFreshness unstamped, and the franchise stops discovering sequels.
    assert fake.search_title_calls == [-8500 * 100]
    assert summary["counters"]["probe_failed"] == 0
    assert summary["probe_failures"] == []

    async with async_session_maker() as s:
        candidate = (
            await s.execute(
                select(DeleteCandidate).where(DeleteCandidate.mal_id == -8500 * 100)
            )
        ).scalars().one()
        assert candidate.status == DeleteCandidateStatus.pending
        assert candidate.detected_by == "sweep_404"
        # Nothing was deleted — that is the admin's call.
        assert candidate.media_id is not None

        freshness = (
            await s.execute(
                select(MediaFreshness).where(MediaFreshness.media_id == candidate.media_id)
            )
        ).scalars().one()
        assert freshness.last_checked_at > datetime.now(UTC) - timedelta(minutes=5), (
            "a 404 must stamp the freshness clock, or the row re-fails nightly forever"
        )


@pytest.mark.asyncio
async def test_404_on_one_media_leaves_its_siblings_refreshed(
    tracked_anime, monkeypatch,
):
    """A 404 is about ONE row, so it must not cost the rest of the franchise
    its refresh — a dead entry among a detective franchise's dozens would
    otherwise freeze the whole umbrella every night.

    Sibling ordering matters: the dead media is added FIRST (lower id →
    refreshed first), so a regression that aborts on the 404 stops before the
    survivor is ever reached. With the survivor first, the loop would have
    refreshed it before dying and the savepoint rollback would be what the
    assertion caught instead — a different bug.
    """
    old = datetime.now(UTC) - timedelta(days=30)
    m_gone, m_alive = -8503 * 100, -8503 * 100 + 1
    async with async_session_maker() as s:
        anime = Anime(mal_id=-8503, title="A-8503")
        s.add(anime)
        await s.flush()
        gone_media = Media(**media_kwargs(anime_id=anime.id, mal_id=m_gone))
        alive_media = Media(**media_kwargs(
            anime_id=anime.id, mal_id=m_alive,
            score=7.5, scored_by=1000, episodes=12, aired_to=date(2020, 6, 30),
        ))
        s.add_all([gone_media, alive_media])
        await s.flush()  # one round-trip; add-order fixes the ids
        s.add(MediaFreshness(
            media_id=gone_media.id, last_checked_at=old, stable_check_count=3,
        ))
        s.add(MediaFreshness(
            media_id=alive_media.id, last_checked_at=old, stable_check_count=3,
        ))
        s.add(AnimeFreshness(
            anime_id=anime.id, last_checked_at=old, stable_check_count=3,
        ))
        await s.commit()
        a_id, alive_id = anime.id, alive_media.id
    tracked_anime.append(a_id)

    # The survivor's payload carries a moved score, so its refresh is a real
    # diff — a sibling that merely "was not rolled back" could pass on an empty
    # refresh, but a committed field change cannot.
    fake = _FakeScraper(
        {m_alive: _payload(score=8.9)}, error_404_for_mal_ids={m_gone},
    )
    summary, _, _ = await _run_dispatcher_harness(
        monkeypatch, fake, [a_id], job_id=8503,
    )

    # The 404 is not a failure, and the survivor did the work.
    assert summary["counters"]["step1_failed"] == 0
    assert summary["counters"]["media_refreshed"] == 1  # the survivor only
    assert summary["counters"]["anime_touched"] == 1
    assert summary["counters"]["media_with_dynamic_changes"] == 1
    assert len(summary["gone_upstream"]) == 1
    assert summary["gone_upstream"][0]["media_mal_id"] == m_gone

    async with async_session_maker() as s:
        alive = (await s.execute(
            select(Media).where(Media.id == alive_id)
        )).scalars().one()
        alive_fresh = (await s.execute(
            select(MediaFreshness).where(MediaFreshness.media_id == alive_id)
        )).scalars().one()
    # The crux: the sibling's refresh must COMMIT — both the field diff and the
    # freshness stamp. A 404 that raises across the shared savepoint loses both.
    assert alive.score == 8.9
    assert alive_fresh.last_checked_at > old
    assert alive_fresh.stable_check_count == 0  # volatile change reset it


@pytest.mark.asyncio
async def test_low_signal_pass_feeds_the_same_counter(tracked_anime, monkeypatch):
    """`delete_candidates_raised` is the sum of BOTH detectors, not just the
    404 path — the Jobs Log tint gates on it, so a sweep that only found
    low-signal entries still has to tint."""
    a_id = await _real_seed(
        mal_id=-8502,
        last_checked_at=datetime.now(UTC) - timedelta(days=30),
        stable_check_count=3,
    )
    tracked_anime.append(a_id)
    fake = _FakeScraper({-8502 * 100: _payload()})

    summary, _, _ = await _run_dispatcher_harness(
        monkeypatch, fake, [a_id], job_id=8502, low_signal_raises=2,
    )

    assert summary["counters"]["step1_failed"] == 0
    assert summary["counters"]["delete_candidates_raised"] == 2


@pytest.mark.asyncio
async def test_504_neither_raises_a_candidate_nor_stamps_the_clock(
    tracked_anime, monkeypatch,
):
    """The regression that matters most. A 504 is MAL being down, not this row
    being dead — backing off on one would let an outage silently push the whole
    catalogue to a 90-day cadence in a single night, and raising candidates
    would queue the entire catalogue up for deletion."""
    stale = datetime.now(UTC) - timedelta(days=30)
    a_id = await _real_seed(mal_id=-8501, last_checked_at=stale, stable_check_count=3)
    tracked_anime.append(a_id)
    fake = _FakeScraper({}, error_504_for_mal_ids={-8501 * 100})

    summary, _, _ = await _run_dispatcher_harness(
        monkeypatch, fake, [a_id], job_id=8501,
    )

    assert summary["counters"]["step1_failed"] == 1
    assert summary["counters"]["delete_candidates_raised"] == 0
    # An outage is a failure, not a departure — it must not land in the list
    # that feeds the delete queue and the "Gone from MAL" card.
    assert summary["gone_upstream"] == []

    async with async_session_maker() as s:
        assert (
            await s.execute(
                select(DeleteCandidate).where(DeleteCandidate.mal_id == -8501 * 100)
            )
        ).scalars().first() is None
        media = (
            await s.execute(select(Media).where(Media.mal_id == -8501 * 100))
        ).scalars().one()
        freshness = (
            await s.execute(
                select(MediaFreshness).where(MediaFreshness.media_id == media.id)
            )
        ).scalars().one()
        assert freshness.last_checked_at == stale, (
            "an outage must leave the clock alone so the row retries next sweep"
        )


def _http_error(status: int, phrase: str) -> httpx.HTTPStatusError:
    """The shape MalScraper reraises an upstream HTTP error in.

    The status is the whole point of the two call sites: `classify_error` tags
    429/5xx as `upstream_outage` (breaker-tripping) and leaves a 404 uncategorised,
    because a 404 is about that one row rather than about MAL."""
    request = httpx.Request("GET", "https://api.myanimelist.net/v2/anime/1")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError(phrase, request=request, response=response)


def _http_404() -> httpx.HTTPStatusError:
    return _http_error(404, "404 Not Found")


def _http_504() -> httpx.HTTPStatusError:
    return _http_error(504, "504 Gateway Timeout")


@pytest.mark.asyncio
async def test_dispatcher_aborts_on_total_upstream_outage(tracked_anime, monkeypatch):
    """Every media 504s (MAL fully down). The sweep must NOT grind through all
    selected anime — after JOBS_SWEEP_ABORT_AFTER_CONSECUTIVE_FAILURES
    consecutive upstream failures it raises TransientUpstreamError so the worker
    fails the job (retryable) and clears maintenance immediately instead of
    holding the window for ~30s × N anime.

    Regression for the v0.14.13 runaway: before the circuit breaker this ran to
    completion, returned a summary, and the job was marked *succeeded*."""
    monkeypatch.setattr(settings, "JOBS_SWEEP_ABORT_AFTER_CONSECUTIVE_FAILURES", 5)
    old = datetime.now(UTC) - timedelta(days=10)
    # One more anime than the threshold so the breaker trips before the last.
    anime_ids = [
        await _real_seed(mal_id=-8150 - i, last_checked_at=old) for i in range(6)
    ]
    tracked_anime.extend(anime_ids)

    fake = _FakeScraper({}, error_for_all=_http_504())

    with pytest.raises(TransientUpstreamError) as exc_info:
        await _run_dispatcher_harness(monkeypatch, fake, anime_ids, job_id=997)

    # Aborted at the threshold — did NOT attempt every anime.
    assert len(fake.refresh_calls) == 5

    # The abort carries the (here: all-failed) stats so the failed job's detail
    # page can still list the 504s instead of showing only the error banner.
    partial = exc_info.value.partial_summary
    assert partial is not None
    assert partial["counters"]["media_refreshed"] == 0
    assert partial["counters"]["step1_failed"] == 5
    assert len(partial["step1_failures"]) == 5
    assert all(
        f["error_category"] == "upstream_outage" for f in partial["step1_failures"]
    )

    # No anime committed a refresh (all failed), so freshness stays untouched.
    async with async_session_maker() as s:
        result = await s.execute(
            select(Anime).where(Anime.id.in_(anime_ids))
            .options(selectinload(Anime.freshness))
        )
        for a in result.scalars().all():
            assert a.freshness.last_checked_at == old


@pytest.mark.asyncio
async def test_dispatcher_abort_carries_partial_stats(tracked_anime, monkeypatch):
    """Partial outage: two anime refresh cleanly, THEN a run of 504s trips the
    breaker. The abort must carry the stats gathered before the outage so the
    300-media-then-outage case shows the work it did, not a bare error.

    Regression for the v0.14.13 follow-up: the mid-loop `raise` used to discard
    the whole result_summary, so a failed sweep lost every counter + failure it
    had already collected."""
    monkeypatch.setattr(settings, "JOBS_SWEEP_ABORT_AFTER_CONSECUTIVE_FAILURES", 3)
    old = datetime.now(UTC) - timedelta(days=10)
    # Seeded in call order → ascending ids → processed good-first (the fake
    # selection orders by anime id), so the two clean refreshes commit before
    # the three consecutive 504s trip the breaker.
    good_ids = [await _real_seed(mal_id=-8160 - i, last_checked_at=old) for i in range(2)]
    bad_ids = [await _real_seed(mal_id=-8170 - i, last_checked_at=old) for i in range(3)]
    tracked_anime.extend(good_ids + bad_ids)

    good_media = {(-8160 - i) * 100: _payload() for i in range(2)}
    bad_media = {(-8170 - i) * 100 for i in range(3)}
    fake = _FakeScraper(good_media, error_504_for_mal_ids=bad_media)

    refresh = AsyncMock()
    monkeypatch.setattr("app.services.scrape_dispatcher.refresh_spoiler_cache_for_anime_ids", refresh)

    with pytest.raises(TransientUpstreamError) as exc_info:
        await _run_dispatcher_harness(
            monkeypatch, fake, good_ids + bad_ids, job_id=996,
        )

    # Two good + exactly threshold bad refresh calls, then abort.
    assert len(fake.refresh_calls) == 5

    partial = exc_info.value.partial_summary
    assert partial is not None
    # The stats gathered before the outage survive on the failed job.
    assert partial["counters"]["media_refreshed"] == 2
    assert partial["counters"]["anime_touched"] == 2
    assert partial["counters"]["step1_failed"] == 3
    assert len(partial["step1_failures"]) == 3
    # So does the spoiler cache of what they committed: the next sweep finds them fresh.
    refresh.assert_awaited_once()
    assert refresh.await_args.args[1] == good_ids


@pytest.mark.asyncio
async def test_dispatcher_partial_anime_failure_rolls_back_media_freshness(
    tracked_anime, monkeypatch,
):
    """Multi-media anime where an EARLIER media refreshes cleanly but a
    LATER one 504s. The step-1 savepoint is per-anime (one begin_nested over
    all its due media), so the earlier media's already-advanced
    stable_check_count MUST roll back — otherwise an intermittent MAL outage
    would silently walk media through the stabilizing graphic without a
    durable refresh.

    `test_dispatcher_isolates_failures_per_anime` does NOT cover this: each
    of its anime has a single media that raises on its first refresh_anime
    call, before _advance_media_freshness ever runs — so no in-flight media
    freshness change exists for the savepoint to undo."""
    old = datetime.now(UTC) - timedelta(days=10)
    m_ok, m_fail = -8301 * 100, -8301 * 100 + 1
    async with async_session_maker() as s:
        anime = Anime(mal_id=-8301, title="A-8301")
        s.add(anime)
        await s.flush()
        # m_ok added first → lower id → refreshed first in the loop. Its
        # fields match _payload() so the refresh is a NO-diff (counter would
        # CLIMB 2 → 3, also leaving the stabilizing bucket) rather than reset.
        ok_media = Media(**media_kwargs(
            anime_id=anime.id, mal_id=m_ok,
            score=7.5, scored_by=1000, episodes=12,
            aired_to=date(2020, 6, 30),
        ))
        fail_media = Media(**media_kwargs(anime_id=anime.id, mal_id=m_fail))
        s.add_all([ok_media, fail_media])
        await s.flush()  # one round-trip; add-order fixes the ids
        s.add(MediaFreshness(
            media_id=ok_media.id, last_checked_at=old, stable_check_count=2,
        ))
        s.add(MediaFreshness(
            media_id=fail_media.id, last_checked_at=old, stable_check_count=1,
        ))
        s.add(AnimeFreshness(
            anime_id=anime.id, last_checked_at=old, stable_check_count=2,
        ))
        await s.commit()
        a_id, ok_id = anime.id, ok_media.id
    tracked_anime.append(a_id)

    fake = _FakeScraper(
        {m_ok: _payload(), m_fail: _payload()}, error_for_mal_id=m_fail,
    )
    summary, _, _ = await _run_dispatcher_harness(
        monkeypatch, fake, [a_id], job_id=8301,
    )

    # Whole anime rolled back — nothing counts as refreshed/touched.
    assert summary["counters"]["media_refreshed"] == 0
    assert summary["counters"]["anime_touched"] == 0
    assert summary["counters"]["step1_failed"] == 1
    # m_ok must actually have been refreshed (then rolled back) for the freshness
    # assertion below to mean anything — guards against a vacuous pass where the
    # loop never reached m_ok (e.g. ordering regressed and m_fail ran first).
    assert sorted(fake.refresh_calls) == sorted([m_ok, m_fail])

    # The crux: m_ok refreshed cleanly but its freshness must be untouched
    # because m_fail's exception rolled back the shared savepoint. (m_fail's own
    # freshness is uninteresting — it raised before _advance_media_freshness.)
    async with async_session_maker() as s:
        ok_fresh = (await s.execute(
            select(MediaFreshness).where(MediaFreshness.media_id == ok_id)
        )).scalars().one()
    assert ok_fresh.stable_check_count == 2  # NOT 3 — savepoint reverted
    assert ok_fresh.last_checked_at == old


# ---------------------------------------------------------------------------
# 7c — relations probe gate (_qualifies_for_relations_probe)
# ---------------------------------------------------------------------------


def _anime_with_freshness(
    stable_check_count: int, last_checked_at: datetime | None = None,
) -> Anime:
    """Synthetic in-memory Anime + AnimeFreshness for gate unit tests.
    No DB round trip needed — the gate reads the loaded ORM objects.
    last_checked_at defaults to None (never probed → past the 7-day floor)."""
    a = Anime(mal_id=-1, title="A")
    a.freshness = AnimeFreshness(
        stable_check_count=stable_check_count, last_checked_at=last_checked_at,
    )
    return a


def test_gate_rejects_currently_airing():
    a = _anime_with_freshness(stable_check_count=10)
    assert _qualifies_for_relations_probe(a, is_currently_airing=True) is False


def test_gate_rejects_stable_below_threshold():
    a = _anime_with_freshness(stable_check_count=2)
    assert _qualifies_for_relations_probe(a, is_currently_airing=False) is False


def test_gate_accepts_stable_at_or_above_threshold_and_not_airing():
    a = _anime_with_freshness(stable_check_count=3)
    assert _qualifies_for_relations_probe(a, is_currently_airing=False) is True


def test_gate_handles_missing_freshness_as_zero():
    """A bare anime row (no sidecar yet) is functionally tier-2 — counter
    treated as 0, gate rejects."""
    a = Anime(mal_id=-1, title="A")
    a.freshness = None
    assert _qualifies_for_relations_probe(a, is_currently_airing=False) is False


def test_gate_rejects_recently_probed_within_floor():
    """v0.14.8: even a stable non-airing anime is skipped if it was probed
    within the last 7 days — keeps the /relations BFS at ~weekly cadence
    when an anime's media drain across consecutive nights."""
    a = _anime_with_freshness(
        stable_check_count=10,
        last_checked_at=datetime.now(UTC) - timedelta(days=2),
    )
    assert _qualifies_for_relations_probe(a, is_currently_airing=False) is False


def test_gate_accepts_when_last_probe_stale():
    a = _anime_with_freshness(
        stable_check_count=10,
        last_checked_at=datetime.now(UTC) - timedelta(days=8),
    )
    assert _qualifies_for_relations_probe(a, is_currently_airing=False) is True


# ---------------------------------------------------------------------------
# 7c — relations probe behaviour (full-dispatcher integration tests)
#
# The probe seeds MalScraper.search_title with each Main media's mal_id and
# attaches discovered media to the existing parent anime via
# `attach_search_result_to_anime`. Filter logic (Music/PV/CM/Hentai/Unknown,
# excluded mal_ids, is_main_story) lives inside search_title and is covered
# by user_scrape's existing test surface; tests here focus on the probe's
# specific responsibilities: which anime qualify, which seeds are passed,
# how attaches are routed, and how failures isolate.
# ---------------------------------------------------------------------------


def _patch_probe_pipeline(monkeypatch):
    """Patch attach_search_result_to_anime + spoiler-recompute hooks at
    the dispatcher's import surface. Returns two recorder lists."""
    attach_calls: list[dict] = []
    recompute_calls: list[int] = []

    async def fake_attach(db, parent_anime, graph, all_info, edges=None, saved_sink=None):
        attach_calls.append({
            "parent_anime_id": parent_anime.id,
            "graph_mal_ids": list(graph.keys()),
            "edges": edges or [],
        })
        existing = {m.mal_id for m in parent_anime.media}
        new_mal_ids = [mal_id for mal_id in graph if mal_id not in existing]
        # Mirror the real attach's saved_sink contract so the probe sees which
        # media landed (drives probe_attached_anime).
        if saved_sink is not None:
            for mal_id in new_mal_ids:
                saved_sink.append({
                    "media_uuid": f"uuid-{mal_id}",
                    "title": all_info.get(mal_id, {}).get("title", str(mal_id)),
                })
        return len(new_mal_ids)

    async def fake_recompute(db, anime_ids):
        recompute_calls.append(list(anime_ids))

    monkeypatch.setattr(
        "app.services.scrape_dispatcher.attach_search_result_to_anime", fake_attach,
    )
    monkeypatch.setattr(
        "app.services.scrape_dispatcher.refresh_spoiler_cache_for_anime_ids",
        fake_recompute,
    )
    return attach_calls, recompute_calls


def _new_graph(seed_mal_id: int, new_mal_id: int) -> tuple:
    """Construct a synthetic search_title return tuple with one new mal_id
    plus the seed. attach (real or faked) decides which to skip. Graph
    entries omit `relation_type` — the dispatcher stamps it via the
    classifier before calling attach."""
    return (
        [
            (
                {
                    seed_mal_id: {"mal_id": seed_mal_id, "media_type": "TV"},
                    new_mal_id: {"mal_id": new_mal_id, "media_type": "TV"},
                },
                [],
                set(),
            )
        ],
        {
            seed_mal_id: {"mal_id": seed_mal_id, "title": "Seed"},
            new_mal_id: {"mal_id": new_mal_id, "title": "Discovered"},
        },
        set(),
    )


@pytest.mark.asyncio
async def test_probe_only_runs_on_tier_3_or_4(tracked_anime, monkeypatch):
    """Three anime — tier 1 (currently airing), tier 2 (stable=1),
    tier 3 (stable=5, finished). search_title must only be invoked
    for the tier-3 anime."""
    a_airing = await _real_seed(
        mal_id=-8301, last_checked_at=datetime.now(UTC) - timedelta(days=10),
        stable_check_count=10, airing_status="Currently Airing",
    )
    a_unstable = await _real_seed(
        mal_id=-8302, last_checked_at=datetime.now(UTC) - timedelta(days=10),
        stable_check_count=1,
    )
    a_tier3 = await _real_seed(
        mal_id=-8303, last_checked_at=datetime.now(UTC) - timedelta(days=10),
        stable_check_count=5,
    )
    tracked_anime.extend([a_airing, a_unstable, a_tier3])

    payloads = {
        -8301 * 100: _payload(airing_status="Currently Airing", aired_to=None),
        -8302 * 100: _payload(),
        -8303 * 100: _payload(),
    }
    fake_scraper = _FakeScraper(payloads)
    summary, _, _ = await _run_dispatcher_harness(
        monkeypatch, fake_scraper, [a_airing, a_unstable, a_tier3],
        patch_probe=True, job_id=7301,
    )

    # search_title called only with the tier-3 anime's main media mal_id.
    assert fake_scraper.search_title_calls == [-8303 * 100]
    assert summary["counters"]["probe_succeeded"] == 1
    assert summary["counters"]["probe_failed"] == 0
    assert summary["counters"]["media_refreshed"] == 3
    assert summary["counters"]["anime_touched"] == 3


@pytest.mark.asyncio
async def test_probe_seeds_search_title_with_each_main_mal_id(
    tracked_anime, monkeypatch,
):
    """Probe must call search_title once per Main media on the parent
    anime — needed to reach disjoint sub-graphs (e.g., a side-story
    branch like Vigilante off BNHA's main). _real_seed creates one main
    per anime; we attach a second main inline. Sidecar edges seeded so
    the in-sweep classifier walks the sequel chain and keeps BOTH labeled
    Main (substance-gate + chain rules promote sequels of the anchor)."""
    from app.models.media import RelationType
    first_main_mal_id = -8410 * 100
    a_id = await _real_seed(
        mal_id=-8410, last_checked_at=datetime.now(UTC) - timedelta(days=10),
        stable_check_count=5,
    )
    tracked_anime.append(a_id)

    second_main_mal_id = first_main_mal_id + 1
    async with async_session_maker() as s:
        # _real_seed media already has a freshness row; fetch its id so
        # we can stamp a sequel edge from it to media2. Stamp episodes +
        # duration_seconds on both so the classifier's substance gate
        # passes — otherwise the non-anchor in the chain gets demoted to
        # side_story and the probe only seeds the anchor.
        result = await s.execute(
            select(Media).where(Media.anime_id == a_id).options(selectinload(Media.relation_edges)),
        )
        first_media = result.scalars().first()
        first_media.episodes = 12
        first_media.duration_seconds = 1440
        s.add(MediaRelationEdges(
            media_id=first_media.id, edges=[[second_main_mal_id, "sequel"]],
        ))
        media2 = Media(**media_kwargs(
            anime_id=a_id, mal_id=second_main_mal_id,
            relation_type=RelationType.Main,
            episodes=12, duration_seconds=1440,
        ))
        s.add(media2)
        await s.flush()
        s.add(MediaFreshness(media_id=media2.id, last_checked_at=None))
        s.add(MediaRelationEdges(
            media_id=media2.id, edges=[[first_main_mal_id, "prequel"]],
        ))
        await s.commit()

    # Sweep refreshes sidecars from each payload's `related_anime` block, so
    # the chain edges must round-trip through the payload too — otherwise
    # _refresh_one_anime clobbers the seeded edges with [] and the
    # in-sweep classifier demotes media2 to side_story before the probe.
    payloads = {
        first_main_mal_id: {
            **_payload(),
            "related_anime": [
                {"node": {"id": second_main_mal_id}, "relation_type": "sequel"},
            ],
        },
        second_main_mal_id: {
            **_payload(),
            "related_anime": [
                {"node": {"id": first_main_mal_id}, "relation_type": "prequel"},
            ],
        },
    }
    fake_scraper = _FakeScraper(payloads)
    await _run_dispatcher_harness(
        monkeypatch, fake_scraper, [a_id], patch_probe=True, job_id=7410,
    )

    assert sorted(fake_scraper.search_title_calls) == sorted(
        [first_main_mal_id, second_main_mal_id]
    )


@pytest.mark.asyncio
async def test_probe_attach_routes_to_parent_anime(tracked_anime, monkeypatch):
    """search_title returns a graph with a new mal_id; the probe must
    invoke attach_search_result_to_anime with the parent anime (not a
    new one) and the same graph."""
    a_id = await _real_seed(
        mal_id=-8420, last_checked_at=datetime.now(UTC) - timedelta(days=10),
        stable_check_count=5,
    )
    tracked_anime.append(a_id)

    seed_mal_id = -8420 * 100
    new_mal_id = -880_420
    payloads = {seed_mal_id: _payload()}
    fake_scraper = _FakeScraper(
        payloads,
        search_title_returns={seed_mal_id: _new_graph(seed_mal_id, new_mal_id)},
    )
    summary, attach_calls, _ = await _run_dispatcher_harness(
        monkeypatch, fake_scraper, [a_id], patch_probe=True, job_id=7420,
    )

    assert len(attach_calls) == 1
    assert attach_calls[0]["parent_anime_id"] == a_id
    assert sorted(attach_calls[0]["graph_mal_ids"]) == sorted([seed_mal_id, new_mal_id])
    assert summary["counters"]["probe_succeeded"] == 1


@pytest.mark.asyncio
async def test_spoiler_cache_recomputes_once_per_sweep(tracked_anime, monkeypatch):
    """Two probe-eligible anime, each surfaces a new mal_id via
    search_title. Recompute must fire exactly ONCE at the end of the
    sweep — never per-attach."""
    a1_id = await _real_seed(
        mal_id=-8601, last_checked_at=datetime.now(UTC) - timedelta(days=10),
        stable_check_count=5,
    )
    a2_id = await _real_seed(
        mal_id=-8602, last_checked_at=datetime.now(UTC) - timedelta(days=10),
        stable_check_count=5,
    )
    tracked_anime.extend([a1_id, a2_id])

    s1, s2 = -8601 * 100, -8602 * 100
    payloads = {s1: _payload(), s2: _payload()}
    fake_scraper = _FakeScraper(
        payloads,
        search_title_returns={
            s1: _new_graph(s1, -660_001),
            s2: _new_graph(s2, -660_002),
        },
    )
    summary, attach_calls, recompute_calls = await _run_dispatcher_harness(
        monkeypatch, fake_scraper, [a1_id, a2_id], patch_probe=True, job_id=7601,
    )

    assert len(attach_calls) == 2
    assert len(recompute_calls) == 1
    assert summary["counters"]["probe_succeeded"] == 2


@pytest.mark.asyncio
async def test_a_refresh_recomputes_the_spoiler_cache_without_an_attach(tracked_anime, monkeypatch):
    """The frontier walks an anime by season and relation type, which a refresh alone can change."""
    a_id = await _real_seed(mal_id=-8701, last_checked_at=datetime.now(UTC))
    tracked_anime.append(a_id)

    fake_scraper = _FakeScraper({-8701 * 100: _payload()})
    _, attach_calls, recompute_calls = await _run_dispatcher_harness(
        monkeypatch, fake_scraper, [a_id], patch_probe=True, job_id=7701,
    )

    assert attach_calls == []
    assert recompute_calls == [[a_id]]


@pytest.mark.asyncio
async def test_spoiler_recompute_failure_does_not_fail_the_sweep(
    tracked_anime, monkeypatch,
):
    """A spoiler-cache recompute failure must not poison the whole sweep
    summary — the per-anime catalog work is already committed by that point.
    The bell should see a success entry with cache_recompute_failed=True so
    admin can act on the cache separately."""
    a_id = await _real_seed(
        mal_id=-8801, last_checked_at=datetime.now(UTC) - timedelta(days=10),
        stable_check_count=5,
    )
    tracked_anime.append(a_id)

    seed_mal_id = -8801 * 100
    payloads = {seed_mal_id: _payload()}
    fake_scraper = _FakeScraper(
        payloads,
        search_title_returns={seed_mal_id: _new_graph(seed_mal_id, -880_001)},
    )

    attach_calls: list[dict] = []

    async def fake_attach(db, parent_anime, graph, all_info, edges=None, saved_sink=None):
        attach_calls.append({
            "parent_anime_id": parent_anime.id,
            "graph_mal_ids": list(graph.keys()),
            "edges": edges or [],
        })
        existing = {m.mal_id for m in parent_anime.media}
        new_mal_ids = [mal_id for mal_id in graph if mal_id not in existing]
        # Mirror the real attach's saved_sink contract so the probe sees which
        # media landed (drives probe_attached_anime).
        if saved_sink is not None:
            for mal_id in new_mal_ids:
                saved_sink.append({
                    "media_uuid": f"uuid-{mal_id}",
                    "title": all_info.get(mal_id, {}).get("title", str(mal_id)),
                })
        return len(new_mal_ids)

    async def boom_recompute(db, anime_ids):
        raise RuntimeError("simulated recompute failure")

    monkeypatch.setattr(
        "app.services.scrape_dispatcher.attach_search_result_to_anime", fake_attach,
    )
    monkeypatch.setattr(
        "app.services.scrape_dispatcher.refresh_spoiler_cache_for_anime_ids",
        boom_recompute,
    )

    summary, _, _ = await _run_dispatcher_harness(
        monkeypatch, fake_scraper, [a_id], patch_probe=False, job_id=8801,
    )

    assert summary["cache_recompute_failed"] is True
    assert summary["counters"]["media_refreshed"] == 1
    assert summary["counters"]["probe_succeeded"] == 1


@pytest.mark.asyncio
async def test_probe_persists_unwanted_media_returned_by_search_title(
    tracked_anime, monkeypatch,
):
    """search_title's BFS classifies entries as Music/PV/CM/Hentai/Unknown
    and surfaces them as `unwanted_media`. The probe must persist those
    so a subsequent sweep doesn't re-fetch them, mirroring user_scrape's
    create_unwanted_media path."""
    a_id = await _real_seed(
        mal_id=-8420 - 1, last_checked_at=datetime.now(UTC) - timedelta(days=10),
        stable_check_count=5,
    )
    tracked_anime.append(a_id)

    seed_mal_id = (-8420 - 1) * 100
    unwanted_set = {(-91111, "Some Music PV", "Music")}
    fake_scraper = _FakeScraper(
        {seed_mal_id: _payload()},
        search_title_returns={seed_mal_id: ([], {}, unwanted_set)},
    )
    monkeypatch.setattr(
        "app.services.scrape_dispatcher.MalScraper", lambda: fake_scraper,
    )
    monkeypatch.setattr(
        "app.services.scrape_dispatcher.ProgressReporter", NoopProgressReporter,
    )
    _patch_select_due(monkeypatch, [a_id])
    _patch_probe_pipeline(monkeypatch)

    try:
        async with async_session_maker() as session:
            job = fake_job(job_id=7421)
            await update_sweep_dispatcher(session, job)

        async with async_session_maker() as s:
            row = (await s.execute(
                select(MediaUnwanted).where(MediaUnwanted.mal_id == -91111)
            )).scalars().first()
        assert row is not None
        assert row.reason == "Music"
    finally:
        async with async_session_maker() as s:
            await s.execute(delete(MediaUnwanted).where(MediaUnwanted.mal_id == -91111))
            await s.commit()


@pytest.mark.asyncio
async def test_relations_probe_failure_preserves_field_diff_but_not_anime_freshness(
    tracked_anime, monkeypatch,
):
    """search_title raises mid-probe. Step 1 (field-diff + MediaFreshness)
    must stay committed; step 2 (AnimeFreshness) must roll back so the
    tier query re-selects the anime on the next sweep."""
    seed_ts = datetime.now(UTC) - timedelta(days=10)
    a_id = await _real_seed(
        mal_id=-8801, last_checked_at=seed_ts,
        stable_check_count=5, score=7.5,
    )
    tracked_anime.append(a_id)

    seed_mal_id = -8801 * 100
    payloads = {seed_mal_id: _payload(score=8.5)}
    fake_scraper = _FakeScraper(
        payloads,
        search_title_error_for_seed=seed_mal_id,
    )
    monkeypatch.setattr(
        "app.services.scrape_dispatcher.MalScraper", lambda: fake_scraper,
    )
    monkeypatch.setattr(
        "app.services.scrape_dispatcher.ProgressReporter", NoopProgressReporter,
    )
    _patch_select_due(monkeypatch, [a_id])
    _attach, recompute_calls = _patch_probe_pipeline(monkeypatch)

    async with async_session_maker() as session:
        job = fake_job(job_id=7801)
        summary = await update_sweep_dispatcher(session, job)

    assert summary["counters"]["probe_failed"] == 1
    assert summary["counters"]["probe_succeeded"] == 0
    # Step-1 refresh committed before the probe ran, so its media count even
    # though the probe failed (they won't re-refresh next sweep — only the
    # probe re-runs, since AnimeFreshness is left stale).
    assert summary["counters"]["media_refreshed"] == 1
    assert summary["counters"]["anime_touched"] == 1
    # v5 captures which anime failed the probe, symmetric to step1_failures.
    assert len(summary["probe_failures"]) == 1
    pf = summary["probe_failures"][0]
    assert pf["title"]
    assert pf["anime_uuid"]
    # What step 1 committed still reaches the spoiler cache.
    assert recompute_calls == [[a_id]]

    async with async_session_maker() as s:
        result = await s.execute(
            select(Anime).where(Anime.id == a_id).options(
                selectinload(Anime.media).selectinload(Media.freshness),
                selectinload(Anime.freshness),
            )
        )
        anime = result.scalars().first()

    # Field-diff committed in step 1.
    assert anime.media[0].score == 8.5
    assert anime.media[0].freshness.last_checked_at > seed_ts
    # AnimeFreshness step rolled back — left at seeded values.
    assert anime.freshness.last_checked_at == seed_ts
    assert anime.freshness.stable_check_count == 5


