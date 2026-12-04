"""`recommender_compute`'s stated rules, each on the smallest synthetic catalogue that shows it.
The prod numbers behind the constants are a study, not a test."""

import json
import math
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from app.models.media import (
    AIRING_STATUS_CURRENTLY_AIRING,
    AIRING_STATUS_FINISHED_AIRING,
    AIRING_STATUS_NOT_YET_AIRED,
    MAIN_STORY_RELATIONS,
    SEASON_ORDER,
)
from app.schemas.media_filter_schema import RatedState
from app.services import recommender_compute as rc
from app.services.filter_service import chronological_media_key
from app.services.rating_service import _rated_state

T0 = datetime(2026, 10, 1, tzinfo=UTC).timestamp()
DAY = rc.DAY
NO_RATINGS = (np.zeros(0, dtype=np.int64), np.zeros(0, dtype="U9"))


def _key(season, year):
    """`search_filters.SEASON_KEY` for one season."""
    return year * 10 + SEASON_ORDER[season] if season and year else None


def _media(media_id, anime_id, *, main=True, episodes=12, duration=1440, year=2024, season="Winter",
           unaired=False, airing=False, aired_from=None, aired_to=None):
    return rc.MediaRow(
        media_id=media_id, anime_id=anime_id, mal_id=media_id, main=main, media_type="TV",
        episodes=episodes, duration_seconds=duration,
        total_watch_time=episodes * duration if episodes and duration else None,
        season_year=year, season_name=season, season_key=_key(season, year),
        aired_from=aired_from, aired_to=aired_to, unaired=unaired, airing=airing,
    )


def _star(anime_id, features, *, uncertainty=0.0, sector=1, region=None, votes=1000.0, genres=(), top_percent=None):
    return rc.StarRow(anime_id, list(features), uncertainty, sector, anime_id if region is None else region,
                      score=7.0, votes=votes, genres=tuple(genres), studios=(), top_percent=top_percent)


def _catalogue(stars, media):
    return rc.catalogue(stars, media, chronological_media_key)


def _rating(media_id, at, status="completed", rating=7.0):
    return rc.RatingRow(media_id, rating, status, at, at if status == "completed" else None, None)


def _ledger(cat, ratings, listings=(), franchise=None):
    """The whole watchlist history known."""
    return rc.ledger(cat, list(ratings), list(listings), franchise=franchise, listed_from=0.0)


# --- The natural history -------------------------------------------------------------------------

@pytest.mark.parametrize(("days", "start", "kept", "dropped"), [
    # One-day import of 238 anime, then a natural pick.
    ({0: (2107.0, 238), 3: (5.0, 1)}, 1, {3}, {0}),
    # A three-day import.
    ({0: (1333.0, 100), 1: (593.0, 64), 2: (760.0, 134), 3: (5.0, 1)}, 3, {3}, {0, 1, 2}),
    # Imports on two weekends with light weekdays between: one import.
    ({0: (400.0, 60), 1: (300.0, 40), 3: (5.0, 1), 4: (4.0, 1), 7: (500.0, 70), 9: (5.0, 1)}, 8, {9}, {3, 4}),
    # Fourteen days away, then six anime (30 h) in one evening: natural.
    ({0: (2000.0, 200), 2: (5.0, 1), 16: (30.0, 6)}, 1, {2, 16}, set()),
    # Four short shows (18 h) the day after a rating: too few anime to be an import.
    ({0: (2000.0, 200), 2: (5.0, 1), 3: (18.0, 4)}, 1, {2, 3}, set()),
    # Thirty old anime four months in: left out, the start unchanged.
    ({0: (2000.0, 200), 2: (5.0, 1), 120: (5.0, 1), 123: (150.0, 30)}, 1, {2, 120}, {123}),
    # Three natural weeks, then a big import: no import phase, that day left out.
    ({0: (5.0, 1), 7: (5.0, 1), 21: (2000.0, 200), 22: (5.0, 1)}, 0, {0, 7, 22}, {21}),
])
def test_natural_days_follow_the_import_rule(days, start, kept, dropped):
    natural, first = rc.natural_days(days, None)
    assert first == start
    assert kept <= natural
    assert not (dropped & natural)


def test_an_override_replaces_the_detected_start():
    natural, first = rc.natural_days({0: (2000.0, 200), 2: (5.0, 1), 9: (5.0, 1)}, 5)
    assert first == 5
    assert natural == {9}


def test_the_override_moment_feeds_the_ledger():
    cat = _franchise_catalogue()
    led = rc.ledger(cat, [_rating(10, T0), _rating(20, T0 + 30 * DAY)], [], override=T0 + 30 * DAY)
    assert led.start == int(T0 // DAY) + 30


def test_a_start_chosen_on_an_import_day_counts_that_day_from_the_chosen_rating_on():
    """The first natural pick shares its day with the import's last ratings, which stay out of
    the order."""
    cat = _catalogue([_star(a, [float(a), 0.0]) for a in range(1, 7)], [_media(a * 10, a) for a in range(1, 7)])
    ratings = [*(_rating(a * 10, T0 + a * 60) for a in range(1, 6)), _rating(60, T0 + 3600)]
    assert rc.ledger(cat, ratings, []).natural == []  # six anime, 29 h: the day reads as the import
    led = rc.ledger(cat, ratings, [], override=T0 + 3600)
    assert [int(cat.anime_id[e.row]) for e in led.natural] == [6]


def test_a_pick_is_listed_when_its_anime_was_on_the_list_at_the_time():
    """By anime, not media: a pick of season one counts as listed when only season two was.
    Before `listed_from` nothing is known."""
    cat = _franchise_catalogue()
    listings = [rc.ListingRow(10, 1, T0 - DAY, None), rc.ListingRow(21, 2, T0 - DAY, None)]
    ratings = [_rating(10, T0), _rating(20, T0 + 2 * DAY), _rating(40, T0 + 4 * DAY)]
    led = rc.ledger(cat, ratings, listings, listed_from=T0 + DAY)
    assert np.isnan(led.pick_listed[0])
    assert led.pick_listed[1:].tolist() == [1.0, 0.0]


def test_a_completed_media_counts_when_it_was_finished():
    """An on_hold → completed edit is stamped by its first watch event, not the rating."""
    paused_then_done = rc.RatingRow(1, 7.0, "completed", T0, T0 + 3 * DAY, None)
    assert rc.event_time(paused_then_done) == T0 + 3 * DAY
    assert rc.event_time(rc.RatingRow(1, 7.0, "on_hold", T0, None, None)) == T0


# --- Candidates and commitment ------------------------------------------------------------------------

def _franchise_catalogue():
    stars = [_star(a, [float(a), 0.0]) for a in (1, 2, 3, 4, 5)]
    media = [
        _media(10, 1),                                              # 1: untouched
        _media(20, 2), _media(21, 2, year=2025), _media(22, 2, main=False),  # 2: S1, S2, a side story
        _media(30, 3), _media(31, 3, year=2025),                    # 3: S1 dropped
        _media(40, 4),                                              # 4: everything watched
        _media(50, 5, unaired=True),                                # 5: nothing aired
    ]
    return _catalogue(stars, media)


def _rated(cat, *pairs):
    """Positions and statuses of the media rated (media id, status)."""
    positions = np.array([cat.position_of[m] for m, _ in pairs], dtype=np.int64)
    return positions, np.array([s for _, s in pairs], dtype="U9")


def test_candidates_are_the_rated_states_with_story_left():
    cat = _franchise_catalogue()
    s = rc.state(cat, T0, *_rated(cat, (20, "completed"), (30, "dropped"), (40, "completed")))
    by_anime = dict(zip(cat.anime_id.tolist(), s.candidate.tolist(), strict=True))
    assert by_anime == {1: True, 2: True, 3: False, 4: False, 5: False}
    assert s.continuation[cat.row_of[2]] and not s.continuation[cat.row_of[1]]


@pytest.mark.parametrize("statuses", [
    {}, {20: "completed"}, {20: "on_hold"}, {20: "dropped"}, {20: "completed", 21: "completed"},
    {21: "completed"}, {20: "completed", 21: "on_hold"}, {20: "completed", 22: "dropped"},
])
def test_the_candidate_rule_agrees_with_the_rated_state(statuses):
    """An unlisted anime is a candidate exactly when its rated state is none, in_progress
    or on_hold — the app's rule, reached through the media rather than the counts. A
    dropped side story drops nothing."""
    cat = _franchise_catalogue()
    s = rc.state(cat, T0, *_rated(cat, *statuses.items()))
    main = {m: v for m, v in statuses.items() if m != 22}
    done = sum(v == "completed" for v in main.values())
    counts = SimpleNamespace(
        n_all=3, done_all=done + (statuses.get(22) == "completed"), n_main=2, done_main=done,
        dropped_main=sum(v == "dropped" for v in main.values()),
        on_hold_main=sum(v == "on_hold" for v in main.values()),
    )
    expected = not statuses or _rated_state(counts) in {RatedState.IN_PROGRESS, RatedState.ON_HOLD}
    assert bool(s.candidate[cat.row_of[2]]) is expected


def test_a_listed_rewatch_is_a_candidate_and_counts_its_hours():
    cat = _franchise_catalogue()
    s = rc.state(cat, T0, *_rated(cat, (40, "completed")), np.array([cat.position_of[40]], dtype=np.int64))
    assert s.candidate[cat.row_of[4]]
    assert s.hours[cat.row_of[4]] == pytest.approx(12 * 1440 / 3600)


def test_the_commitment_sums_what_is_listed_not_the_whole_story():
    """Listing S1 again beside S2 makes the commitment both; unlisted, it is S2 alone."""
    cat = _franchise_catalogue()
    rated = _rated(cat, (20, "completed"))
    season = 12 * 1440 / 3600
    assert rc.state(cat, T0, *rated).hours[cat.row_of[2]] == pytest.approx(season)
    both = np.array([cat.position_of[20], cat.position_of[21]], dtype=np.int64)
    assert rc.state(cat, T0, *rated, both).hours[cat.row_of[2]] == pytest.approx(2 * season)


def test_a_standalone_media_is_a_commitment_of_its_own():
    """A 20 h+ media stands alone when it comes first, and ends the sum when it comes later."""
    long = {"episodes": 60, "duration": 1440}
    media = [
        _media(10, 1, year=2020, **long), _media(11, 1, year=2021),
        _media(20, 2, year=2020), _media(21, 2, year=2021), _media(22, 2, year=2022, **long),
    ]
    cat = _catalogue([_star(1, [0.0]), _star(2, [1.0])], media)
    hours = rc.state(cat, T0, *NO_RATINGS).hours
    assert hours[cat.row_of[1]] == pytest.approx(60 * 1440 / 3600)
    assert hours[cat.row_of[2]] == pytest.approx(2 * 12 * 1440 / 3600)


# --- Readiness ----------------------------------------------------------------------------------------

def test_the_hot_setting_leaves_out_hot_anime_and_waiting_ones_never_show():
    """Off, anything the watchlist would call Hot is no candidate: an airing season even in
    its finale week, or, read off the whole main story of an unlisted anime, a season due
    next season. A listed rewatch whose sequel has not landed is Waiting, and never shown."""
    media = [
        _media(10, 1, airing=True, aired_from=date(2026, 7, 13)),
        _media(20, 2), _media(21, 2, unaired=True, year=2026, season="Fall"),
        _media(30, 3, aired_to=date(2026, 3, 20)),
        _media(40, 4), _media(41, 4, unaired=True, year=2028, season="Winter"),
    ]
    cat = _catalogue([_star(a, [float(a)]) for a in (1, 2, 3, 4)], media)
    rewatch = [rc.ListingRow(40, 1, T0 - DAY, None), rc.ListingRow(41, 1, T0 - DAY, None)]
    led = _ledger(cat, [_rating(40, T0 - 30 * DAY)], rewatch)
    assert {p.anime_id for p in rc.recommend(cat, led, T0, hot=False)} == {3}
    assert {p.anime_id for p in rc.recommend(cat, led, T0)} == {1, 2, 3}


def test_a_listed_unaired_sequel_leaves_the_aired_season_a_candidate():
    """With only an unannounced sequel listed, the list commits to nothing yet, so the verdict
    reads the main story like an unlisted anime's: the aired season left is ready, not
    Waiting on the sequel."""
    media = [_media(10, 1, year=2020), _media(11, 1, year=2021), _media(12, 1, unaired=True, year=None, season=None)]
    cat = _catalogue([_star(1, [0.0])], media)
    led = _ledger(cat, [_rating(10, T0 - 30 * DAY)], [rc.ListingRow(12, 1, T0 - DAY, None)])
    assert [p.anime_id for p in rc.recommend(cat, led, T0)] == [1]


def test_a_hot_anime_with_nothing_to_start_now_waits():
    """Season one watched and listed again beside a sequel due next season: the watchlist
    calls it Hot, but all there is to start now is the rewatch, months early — so it is no
    candidate until the sequel airs."""
    media = [_media(10, 1, year=2026, season="Summer"), _media(11, 1, unaired=True, year=2027, season="Winter")]
    cat = _catalogue([_star(1, [0.0])], media)
    listing = [rc.ListingRow(10, 1, T0 - DAY, None), rc.ListingRow(11, 1, T0 - DAY, None)]
    led = _ledger(cat, [_rating(10, T0 - 30 * DAY)], listing)
    items = [cat.ready[cat.position_of[m]]._replace(watch_status=s) for m, s in ((10, "completed"), (11, None))]
    assert rc.readiness(items, False, None, rc.next_season_key(T0)) == "hot"
    assert rc.recommend(cat, led, T0) == []


def test_the_franchise_signals_reach_the_verdict():
    """A listed season is Hot when the franchise has an unlisted season airing — the signal
    the watchlist's own query computes, dropped seasons already excused."""
    cat = _catalogue([_star(1, [0.0])], [_media(10, 1), _media(11, 1, year=2026, airing=True)])
    listing = [rc.ListingRow(10, 1, T0 - DAY, None)]
    airing = _ledger(cat, [], listing, franchise={1: (True, None)})
    quiet = _ledger(cat, [], listing, franchise={1: (False, None)})
    assert rc.recommend(cat, airing, T0, hot=False) == []
    assert [p.anime_id for p in rc.recommend(cat, quiet, T0, hot=False)] == [1]


_CASES = json.loads(
    (Path(__file__).resolve().parents[2] / "frontend" / "src" / "tests" / "fixtures" / "readiness-cases.json").read_text()
)
_NOW = datetime.fromisoformat(_CASES["now"]).timestamp()
_PHASE = {
    AIRING_STATUS_FINISHED_AIRING: "aired", AIRING_STATUS_CURRENTLY_AIRING: "airing",
    AIRING_STATUS_NOT_YET_AIRED: "unaired",
}


@pytest.mark.parametrize("case", _CASES["cases"], ids=[c["label"] for c in _CASES["cases"]])
def test_the_verdict_matches_the_watchlists(case):
    """The watchlist's own case table, walked by the backend's rule."""
    items = []
    for raw in case["items"]:
        o = {**_CASES["defaults"], **raw}
        items.append(rc.ReadyItem(
            main=o["relation_type"] in MAIN_STORY_RELATIONS, phase=_PHASE[o["airing_status"]],
            season_key=_key(*o["season"]) if o["season"] else None,
            watch_status=o["watch_status"], total_watch_time=o["total_watch_time"],
        ))
    upcoming = _key(*case["franchise_upcoming"]) if case.get("franchise_upcoming") else None
    verdict = rc.readiness(items, case.get("franchise_airing", False), upcoming, rc.next_season_key(_NOW))
    assert verdict == case["expected"]


def test_next_season_rolls_fall_into_winter():
    assert rc.next_season_key(datetime(2026, 11, 15, tzinfo=UTC).timestamp()) == _key("Winter", 2027)


@pytest.mark.parametrize(("media", "bucket"), [
    # Airing, the finale weeks ahead: its own bucket, apart from what just finished.
    ({"airing": True, "aired_from": date(2026, 9, 20), "episodes": 12}, 0),
    # Airing with no end date and no episode count: still airing.
    ({"airing": True, "aired_from": date(2026, 9, 20), "episodes": None}, 0),
    # Its finale airs in three days: finale week counts with the month after.
    ({"airing": True, "aired_from": date(2026, 7, 13), "episodes": 12}, 1),
    # Finished ten days ago.
    ({"aired_to": date(2026, 9, 21)}, 1),
    # Finished two months ago.
    ({"aired_to": date(2026, 8, 1)}, 2),
    # No dates at all.
    ({}, 6),
])
def test_freshness_runs_from_the_finale_not_the_start(media, bucket):
    cat = _catalogue([_star(1, [0.0])], [_media(10, 1, **media)])
    assert rc.finale_bucket(rc.state(cat, T0, *NO_RATINGS).finale, T0)[0] == bucket


# --- Features ------------------------------------------------------------------------------------------

def test_continuing_the_last_pick_is_the_nearest_thing_to_it():
    """The galaxy distance puts a star's own row at infinity; the lag features count a
    continuation of the pick as the closest candidate instead."""
    media = [_media(10, 1), _media(11, 1, year=2025)] + [_media(10 * a, a) for a in range(2, 7)]
    cat = _catalogue([_star(a, [float(a)]) for a in range(1, 7)], media)
    dec = rc.decide(cat, _ledger(cat, [_rating(10, T0)]), T0 + DAY)
    assert cat.anime_id[dec.rows[dec.X[:, rc.COLUMN["F1_sim_lag1"]].argmax()]] == 1


def test_similarity_carries_each_stars_uncertainty():
    """Two candidates equally far from the pick in features: the one the catalogue says
    less about sits farther. Fails if a plain distance replaces the galaxy's."""
    stars = [_star(1, [0.0, 0.0]), _star(2, [1.0, 0.0]), _star(3, [0.0, 1.0], uncertainty=5.0), _star(4, [9.0, 9.0])]
    cat = _catalogue(stars, [_media(10 * a, a) for a in range(1, 5)])
    dec = rc.decide(cat, _ledger(cat, [_rating(10, T0)]), T0 + DAY)
    sim = dict(zip(cat.anime_id[dec.rows].tolist(), dec.X[:, rc.COLUMN["F1_sim_lag1"]].tolist(), strict=True))
    assert sim[2] > sim[3]


def test_the_watchlist_features_stay_unstandardised():
    """A listed anime's priority reads 1, not the z of a handful among thousands."""
    cat = _wide_catalogue()
    led = _ledger(cat, [], [rc.ListingRow(1, 1, T0 - DAY, None)])
    dec = rc.decide(cat, led, T0)
    assert sorted(set(dec.X[:, rc.COLUMN["W_p1"]].tolist())) == [0.0, 1.0]


def test_the_list_is_unknown_before_listed_from():
    """Replayed before the watchlist's history starts, today's list reads as empty: no listed
    anime, no watchlist feature."""
    cat = _wide_catalogue()
    listing = [rc.ListingRow(1, 1, T0 - 10 * DAY, None)]
    led = rc.ledger(cat, [], listing, listed_from=T0)
    assert not rc.decide(cat, led, T0 - DAY).listed.any()
    assert rc.decide(cat, led, T0).listed.any()


# --- The row ---------------------------------------------------------------------------------------------

def test_caps_follow_the_users_own_mix_pulled_toward_the_pool():
    led = _ledger(_franchise_catalogue(), [])
    assert rc.caps(led) == (round(rc.ROW * rc.POOLED_LISTED), round(rc.ROW * rc.POOLED_CONTINUATION))
    listed_cap, cont_cap = rc.caps(led._replace(pick_listed=np.zeros(80), pick_cont=np.ones(80, dtype=bool)))
    assert listed_cap < round(rc.ROW * rc.POOLED_LISTED) and cont_cap > round(rc.ROW * rc.POOLED_CONTINUATION)


def _wide_catalogue(n=120, regions=30):
    stars = [_star(a, [float(a % 7), float(a % 5)], sector=a % 3, region=a % regions, votes=10.0 * a)
             for a in range(1, n + 1)]
    return _catalogue(stars, [_media(a, a) for a in range(1, n + 1)])


def test_the_row_holds_its_caps_and_slots_and_ranks_everyone_once():
    cat = _wide_catalogue()
    dec = rc.decide(cat, _ledger(cat, []), T0)
    n = len(dec.rows)
    listed = np.zeros(n, dtype=bool)
    listed[:40] = True
    dec = dec._replace(listed=listed, coverage=np.where(cat.region == 0, 0.0, 0.5))
    score = np.where(listed, 10.0, 0.0) + np.linspace(1, 0, n)  # the listed would fill the row
    order, explored = rc.slate(score, dec, cat, listed_cap=5, cont_cap=5)
    assert sorted(order.tolist()) == list(range(n))
    first = order[: rc.ROW]
    assert listed[first].sum() == 5
    assert [i + 1 for i in np.flatnonzero(explored[: rc.ROW])] == list(rc.EXPLORE_SLOTS)
    assert set(cat.region[dec.rows[order[explored]]]) == {0}


def test_a_region_holds_at_most_three_tiles_per_window():
    """The four best-scored anime share one region: the window takes three of them and the
    fourth waits for the next one."""
    cat = _wide_catalogue()
    dec = rc.decide(cat, _ledger(cat, []), T0)
    dec = dec._replace(coverage=np.where(cat.region == 0, 0.0, 0.5))
    crowded = cat.region[dec.rows] == 1
    score = np.where(crowded, 10.0, 0.0) + np.linspace(1, 0, len(dec.rows))
    order, _ = rc.slate(score, dec, cat, listed_cap=rc.ROW, cont_cap=rc.ROW)
    assert crowded.sum() == 4
    assert crowded[order[: rc.ROW]].sum() == rc.REGION_CAP
    assert crowded[order[rc.ROW : 2 * rc.ROW]].sum() == 1


def test_the_explore_slots_lean_toward_the_users_lengths():
    """Explore candidates alike but for the user's taste for their length: the one whose
    length bucket they pick most often takes the first slot."""
    cat = _wide_catalogue()
    dec = rc.decide(cat, _ledger(cat, []), T0)
    pool = np.flatnonzero(cat.region[dec.rows] == 0)
    X = dec.X.copy()
    X[:, rc.COLUMN["F9_len_propensity"]] = 0.0
    X[pool[-1], rc.COLUMN["F9_len_propensity"]] = 1.0
    dec = dec._replace(X=X, coverage=np.where(cat.region == 0, 0.0, 0.5))
    order, _ = rc.slate(np.linspace(1, 0, len(dec.rows)), dec, cat, listed_cap=rc.ROW, cont_cap=rc.ROW)
    assert order[rc.EXPLORE_SLOTS[0] - 1] == pool[-1]


def test_a_continuation_reads_continue_even_when_listed():
    """A listed continuation reads continue, not watchlist."""
    cat = _franchise_catalogue()
    led = _ledger(cat, [_rating(20, T0 - 10 * DAY)], [rc.ListingRow(21, 1, T0 - DAY, None)])
    assert {p.anime_id: p.kind for p in rc.recommend(cat, led, T0)}[2] == "continue"


def test_a_fresh_pick_names_what_made_it_fresh():
    """Release age or finale, whichever adds more: rows 0-2 lead on age, the rest on their
    finale, so swapping the comparison swaps the answers. A finale due this week reads as due
    for certain, and one in the last month names its day, only when dated; older ones take their
    tier from their own day. Unknown names nothing."""
    today = rc._day(T0)
    rows = [  # (release-age bucket, finale day, dated), then what it names
        ((2, 0.0, True), "started-2y"),
        ((5, 0.0, True), "started-old"),
        ((6, 0.0, True), None),
        ((0, math.inf, False), "airing"),
        ((0, today + 3, True), "soon"),
        ((0, today + 3, False), "expected"),
        ((0, today - 1, True), "finished:2026-09-30"),
        ((0, today - 10, False), "finished-month"),
        ((0, today - 200, True), "finished-year"),
        ((0, today - 500, True), "finished-2y"),
        ((0, today - 1000, True), "finished-5y"),
        ((0, today - 3000, True), "finished-10y"),
        ((0, today - 4000, True), "finished-old"),
        ((0, math.nan, True), None),
    ]
    cat = _wide_catalogue(n=len(rows))
    dec = rc.decide(cat, _ledger(cat, []), T0)
    X = np.zeros_like(dec.X)
    X[:3, rc.COLUMN["F8_age_propensity"]] = 1.0
    X[3:, rc.COLUMN["F10_finale_propensity"]] = 1.0
    age, day, dated = (np.array(column) for column in zip(*(r for r, _ in rows), strict=True))
    dec = dec._replace(X=X, age=age, finale_day=day.astype(float), finale_dated=dated)
    w = rc.weight_vector(rc.WEIGHTS)
    assert [rc.fresh_detail(dec, w, i, T0) for i in range(len(rows))] == [named for _, named in rows]


def test_a_commitment_s_finale_is_dated_when_its_last_media_s_is():
    """A single episode with only its start date is dated; an airing season without an end
    date after an old dated movie is not, since it is the last."""
    movie = {"episodes": 1}
    media = [
        _media(10, 1, aired_from=date(2026, 4, 1), aired_to=date(2026, 6, 20)),
        _media(11, 1, **movie, aired_from=date(2026, 9, 25)),
        _media(20, 2, **movie, aired_from=date(2020, 1, 1), aired_to=date(2020, 1, 1)),
        _media(21, 2, airing=True, aired_from=date(2026, 9, 1)),
    ]
    cat = _catalogue([_star(a, [0.0]) for a in (1, 2)], media)
    dated = rc.state(cat, T0, *NO_RATINGS).finale_dated
    assert [bool(dated[cat.row_of[a]]) for a in (1, 2)] == [True, False]


def test_a_new_user_gets_the_catalogue_s_popular_picks():
    cat = _wide_catalogue(regions=1)
    picks = rc.recommend(cat, _ledger(cat, []), T0)
    assert len(picks) == len(cat.anime_id)
    plain = [p for p in picks[: rc.ROW] if p.kind != "explore"]
    assert {p.kind for p in plain} == {"popular"}
    votes = [cat.votes[cat.row_of[p.anime_id]] for p in plain]
    assert votes == sorted(votes, reverse=True)


# --- The observed-over-expected model -------------------------------------------------------------

def _days(*pairs):
    """Natural picks, one anime a day: (media id, days before T0)."""
    return [_rating(m, T0 - d * DAY) for m, d in pairs]


def test_consecutive_finishes_of_one_anime_are_one_run():
    """Two seasons on different days are one pick with their hours summed; coming back to the
    anime after another is a new one."""
    media = [_media(10, 1), _media(11, 1, year=2025), _media(20, 2)]
    cat = _catalogue([_star(1, [0.0]), _star(2, [1.0])], media)
    led = _ledger(cat, _days((10, 9), (11, 7), (20, 5)))
    assert [(int(cat.anime_id[r.row]), r.hours) for r in led.runs] == [(1, pytest.approx(2 * 12 * 1440 / 3600)), (2, pytest.approx(4.8))]
    led = _ledger(cat, _days((10, 9), (20, 7), (11, 5)))
    assert [int(cat.anime_id[r.row]) for r in led.runs] == [1, 2, 1]


def test_the_estimator_pools_recency_weighted_picks_under_one_shrinkage():
    """λ = (O + κm)/(E + κ): the prior with no data; a pick among the last ten counts whole,
    one past the last fifty a quarter, and the import a quarter too."""
    tally = rc._Tally([2.0, 1.0], 2.0, runs=60)
    assert tally.lam(60).tolist() == [2.0, 1.0]
    tally.record(59, np.array([1.0, 0.0]), np.array([0.5, 0.5]))
    assert tally.lam(60).tolist() == pytest.approx([(1 + 4) / (0.5 + 2), 2 / (0.5 + 2)])
    old = rc._Tally([1.0, 1.0], 2.0, runs=60)
    old.record(0, np.array([1.0, 0.0]), np.array([0.5, 0.5]))
    for j in range(1, 60):
        old.record(j)
    imported = (np.array([1.0, 0.0]), np.array([0.5, 0.5]))
    fresh = rc._Tally([1.0, 1.0], 2.0, runs=60)
    assert old.lam(60).tolist() == pytest.approx(fresh.lam(60, imported).tolist())
    assert old.lam(60)[0] == pytest.approx((0.25 + 2) / (0.125 + 2))


def test_genres_reduce_with_the_neutral_ones_silent():
    """BL ×10, Comedy ×1, Romance ×2 read ×6.9: the mean of log λ weighted by |log λ|."""
    loglam = np.log([10.0, 1.0, 2.0])
    assert math.exp(rc.genre_reduce(np.array([[1.0, 1.0, 1.0]]), loglam)[0]) == pytest.approx(6.89, abs=0.01)
    assert rc.genre_reduce(np.array([[0.0, 1.0, 0.0]]), loglam)[0] == 0.0


def _verdict_catalogue():
    """Mostly Top 1% anime, so each sits above a random candidate's chance with its MAL line still
    past ×1.2; the rest Top 60% and one unscored, alike in everything else."""
    tops = [1.0] * 12 + [60.0] * 8 + [None]
    stars = [_star(a, [float(a)], top_percent=top) for a, top in enumerate(tops, start=1)]
    return _catalogue(stars, [_media(a * 10, a) for a in range(1, len(tops) + 1)])


def test_a_new_user_gets_new_but_not_bad_with_three_verdicts():
    """With nothing picked, the site rank orders the catalogue: a Top 1% anime is likelier than a
    random one and lifted ×1.43 by its MAL line, so Recommended; a Top 60% one is merely ranked;
    the unscored one is over ten times less likely than a random pick. Every tile is unlisted
    alike, so no watchlist line shows."""
    cat = _verdict_catalogue()
    tiles = rc.rank(cat, _ledger(cat, []), T0)
    verdicts = [t.verdict for t in tiles]
    assert verdicts == ["recommended"] * 12 + ["ranked"] * 8 + ["not_recommended"]
    top = tiles[0]
    assert top.heading == "mal" and [(ln.concept, round(ln.multiplier, 2)) for ln in top.lines] == [("mal", 1.43)]
    assert top.lines[0].facts == {"top_percent": 1}
    assert not any(ln.concept == "watchlist" for t in tiles for ln in t.lines)


def test_likelier_than_random_is_not_enough_without_a_reason():
    """Every candidate Top 1% but one Top 60%: the top ones sit above 1/n, but their MAL line,
    centred over the catalogue, reads under ×1.2, so they are ranked, not recommended."""
    stars = [_star(a, [float(a)], top_percent=1.0 if a > 1 else 60.0) for a in range(1, 21)]
    cat = _catalogue(stars, [_media(a * 10, a) for a in range(1, 21)])
    tiles = {t.anime_id: t for t in rc.rank(cat, _ledger(cat, []), T0)}
    assert {tiles[a].verdict for a in range(2, 21)} == {"ranked"}


def test_a_new_user_reads_the_population_priors():
    """Nothing picked yet: a high-priority entry outranks a low one, which outranks the unlisted;
    a finale ten days back outranks an unknown one, which outranks one three years back."""
    media = [_media(a * 10, a) for a in range(1, 5)] + [
        _media(50, 5, aired_from=date(2026, 7, 1), aired_to=date(2026, 9, 21)),
        _media(60, 6, aired_from=date(2023, 7, 1), aired_to=date(2023, 9, 21)),
    ]
    cat = _catalogue([_star(a, [float(a)]) for a in range(1, 7)], media)
    listing = [rc.ListingRow(10, 3, T0 - DAY, None), rc.ListingRow(20, 1, T0 - DAY, None)]
    rank = {t.anime_id: t.rank for t in rc.rank(cat, _ledger(cat, [], listing), T0)}
    assert rank[2] < rank[1] < rank[3]
    assert rank[5] < rank[4] < rank[6]


def test_a_users_own_picks_lift_the_genre_they_pick():
    """Three natural picks of an Isekai among mostly dramas: the Isekai left outrank their drama
    twins, each with a genre line naming it."""
    stars = [_star(a, [float(a)], genres=("Isekai",) if a <= 6 else ("Drama",)) for a in range(1, 31)]
    cat = _catalogue(stars, [_media(a * 10, a) for a in range(1, 31)])
    tiles = rc.rank(cat, _ledger(cat, _days((10, 30), (20, 20), (30, 10))), T0)
    assert {t.anime_id for t in tiles[:3]} == {4, 5, 6}
    genre = next(ln for ln in tiles[0].lines if ln.concept == "genre")
    assert genre.facts == {"genres": ["Isekai"]} and genre.multiplier > 1.2


def _franchises():
    """Anime 1's second season aired only after its first was watched; anime 2's was there all
    along. Anime 3, 4 and 5 stand alone."""
    media = [
        _media(10, 1, aired_from=date(2025, 1, 1)), _media(11, 1, aired_from=date(2026, 8, 1)),
        _media(20, 2, aired_from=date(2024, 1, 1)), _media(21, 2, aired_from=date(2024, 7, 1)),
        *(_media(a * 10, a, aired_from=date(2024, 1, 1)) for a in (3, 4, 5)),
    ]
    stars = [_star(a, [float(a)], genres=("Drama",) if a % 2 else ("Comedy",), top_percent=10.0 * a) for a in range(1, 6)]
    return _catalogue(stars, media)


def test_momentum_counts_only_when_the_next_part_was_watchable():
    """Anime 1's next season did not exist when the user left it, so how long ago that was is no
    momentum: ×1, and its line names no last watch. Anime 2's did."""
    cat = _franchises()
    led = _ledger(cat, _days((10, 300), (20, 100), (30, 20)))
    m = rc._replay(cat, led, T0)
    at = {int(cat.anime_id[r]): i for i, r in enumerate(m.M.C.tolist())}
    assert m.eligible[at[2]] and not m.eligible[at[1]]
    assert m.static["momentum"][at[1]] == 0.0
    assert rc._facts(at[1], "continuation", m, cat, 0.5) == {"continues": True}
    assert rc._facts(at[2], "continuation", m, cat, 0.5) == {"continues": True, "last_watched_ago": 2}


def test_taste_reads_neutral_on_a_continuation():
    """A continuation's kind was decided when its first part started: genre, galaxy, MAL and
    release read ×1 on it, and the fresh finale curve too, while its own kind's curve applies."""
    cat = _franchises()
    m = rc._replay(cat, _ledger(cat, _days((10, 300), (20, 100), (30, 20))), T0)
    fresh_side = ("genre", "sector", "region", "mal", "release", "finale_fresh")
    for f in fresh_side:
        assert not m.static[f][m.cont].any(), f
    assert m.static["genre"][~m.cont].any() and m.static["mal"][~m.cont].any()
    assert not m.static["finale_sequel"][~m.cont].any()


def test_the_next_part_takes_the_binge_rate():
    """A finish asks only when a next part was there: anime 1's first season, before its second
    aired, does not. The user went straight on after one of two finishes that did: 4/7 under the
    Beta(3, 2) prior. Their last pick left one, so it leads the ranking at that chance, its line
    reading the rate."""
    cat = _franchises()
    led = _ledger(cat, _days((10, 300), (11, 40), (20, 100), (21, 90), (30, 50)))
    assert rc.binge_rate(cat, led) == (1, 1, pytest.approx(4 / 6))
    cat = _catalogue(
        [_star(a, [float(a)]) for a in range(1, 6)],
        [_media(10, 1), _media(11, 1, year=2025), _media(20, 2), _media(21, 2, year=2025),
         _media(30, 3), _media(40, 4), _media(50, 5), _media(51, 5, year=2025)],
    )
    led = _ledger(cat, _days((10, 9), (11, 8), (20, 7), (30, 6), (50, 5)))
    assert rc.binge_rate(cat, led) == (2, 1, pytest.approx(4 / 7))
    top = rc.rank(cat, led, T0)[0]
    assert top.anime_id == 5 and top.verdict == "recommended"
    assert [ln.facts for ln in top.lines if ln.concept == "next_part"] == [{"rate": pytest.approx(4 / 7)}]


def _hot_catalogue():
    """Anime 1 airing and 2 with a season due next season: both hot. Anime 3 finished."""
    media = [
        _media(10, 1, airing=True, aired_from=date(2026, 7, 13)),
        _media(20, 2), _media(21, 2, unaired=True, year=2026, season="Fall"),
        _media(30, 3, aired_to=date(2026, 3, 20)),
    ]
    return _catalogue([_star(a, [float(a)]) for a in (1, 2, 3)], media)


def test_hot_anime_follow_the_rest_when_the_setting_is_off():
    """Listed high, airing anime 1 outscores the rest: first with the setting on, behind the
    anime that isn't hot with it off, flagged hot either way."""
    cat = _hot_catalogue()
    led = _ledger(cat, [], [rc.ListingRow(10, 1, T0 - DAY, None)])
    on, off = rc.rank(cat, led, T0), rc.rank(cat, led, T0, hot=False)
    assert on[0].anime_id == 1
    assert off[0].anime_id == 3
    assert {t.anime_id for t in off if t.hot} == {1, 2} == {t.anime_id for t in on if t.hot}


def test_the_model_sees_the_logits_candidates():
    """The same who-is-a-candidate as `recommend`, the hot ones flagged rather than dropped."""
    cat = _hot_catalogue()
    led = _ledger(cat, [_rating(30, T0 - 30 * DAY, status="on_hold")])
    tiles = rc.rank(cat, led, T0)
    assert {t.anime_id for t in tiles} == {p.anime_id for p in rc.recommend(cat, led, T0)}
    assert {t.anime_id for t in tiles if not t.hot} == {p.anime_id for p in rc.recommend(cat, led, T0, hot=False)}
