"""`recommender_compute`'s stated rules, each on the smallest synthetic catalogue that shows it.
The prod numbers behind the constants are a study, not a test."""

import io
import json
import math
import typing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from app.daos.recommendation_dao import _stored, named
from app.models.media import (
    AIRING_STATUS_CURRENTLY_AIRING,
    AIRING_STATUS_FINISHED_AIRING,
    AIRING_STATUS_NOT_YET_AIRED,
    MAIN_STORY_RELATIONS,
    SEASON_ORDER,
)
from app.schemas.media_filter_schema import RatedState
from app.schemas.recommendation_schema import ReasonLine, Timing
from app.services import recommender_compute as rc
from app.services.filter_service import chronological_media_key
from app.services.rating_service import _rated_state
from app.services.recommender_service import not_ranked

pytestmark = pytest.mark.nodb

T0 = datetime(2026, 10, 1, tzinfo=UTC).timestamp()
DAY = rc.DAY
NO_RATINGS = (np.zeros(0, dtype=np.int64), np.zeros(0, dtype="U9"))


def _key(season, year):
    """`search_filters.SEASON_KEY` for one season."""
    return year * 10 + SEASON_ORDER[season] if season and year else None


def _media(media_id, anime_id, *, main=True, episodes=12, duration=1440, year=2024, season="Winter",
           unaired=False, airing=False, aired_from=None, premiere_day=None, aired_to=None, ended_in=None, awaited=None):
    """Without a date, a media ended in `ended_in`, else in its `year`, as `FINISHED_IN` reads it."""
    finished_on = aired_to or aired_from
    return rc.MediaRow(
        media_id=media_id, anime_id=anime_id, mal_id=media_id, main=main, media_type="TV",
        episodes=episodes, duration_seconds=duration,
        total_watch_time=episodes * duration if episodes and duration else None,
        season_year=year, season_name=season, season_key=_key(season, year),
        premiere_day=premiere_day or aired_from, aired_to=aired_to, finished_on=finished_on,
        finished_in=None if finished_on else ended_in or year, unaired=unaired, airing=airing,
        awaited=main if awaited is None else awaited,
    )


def _star(anime_id, features, *, uncertainty=0.0, sector=1, region=None, votes=1000.0, genres=(), top_percent=None):
    return rc.StarRow(anime_id, list(features), uncertainty, sector, anime_id if region is None else region,
                      score=7.0, votes=votes, genres=tuple(genres), top_percent=top_percent)


def _catalogue(stars, media):
    return rc.catalogue(stars, media, chronological_media_key)


def _logged(media_id, *log, rating=7.0):
    """A rating with its log, (time, status, episodes) in order."""
    return rc.RatingRow(media_id, rating, None, log)


def _rating(media_id, at, status="completed", rating=7.0):
    return _logged(media_id, (at, status, None), rating=rating)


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


def test_a_pause_and_its_completion_are_one_pick_dated_at_the_pause():
    """Paused at 5 of 12 episodes, finished three days later and rewatched after six more, nothing
    between: the start carries the 5 episodes, the finish the other 7, the rewatch all 12, and the
    three are one run dated at the start."""
    cat = _franchise_catalogue()
    led = _ledger(cat, [_logged(40, (T0, "on_hold", 5), (T0 + 3 * DAY, "completed", 12), (T0 + 9 * DAY, "completed", 12))])
    assert [(e.t, e.hours, e.kind) for e in led.natural] == [
        (T0, pytest.approx(2.0), "start"), (T0 + 3 * DAY, pytest.approx(2.8), "finish"),
        (T0 + 9 * DAY, pytest.approx(4.8), "rewatch"),
    ]
    assert [(int(cat.anime_id[r.row]), r.t, r.kind) for r in led.runs] == [(4, T0, "")]


def test_a_rewatch_before_the_next_season_dates_that_pick_at_the_rewatch():
    """S1 watched, another anime, then S1 rewatched and S2 started the next day: the rewatch and S2
    are one run, dated at the rewatch. Without S2 the rewatch is a run of its own, of rewatches only."""
    cat = _franchise_catalogue()
    first, rewatched, between = (T0, "completed", None), (T0 + 20 * DAY, "completed", None), _rating(10, T0 + 10 * DAY)
    led = _ledger(cat, [_logged(20, first, rewatched), between, _rating(21, T0 + 21 * DAY)])
    assert [(int(cat.anime_id[r.row]), r.t, r.kind) for r in led.runs] == [
        (2, T0, "start"), (1, T0 + 10 * DAY, "start"), (2, T0 + 20 * DAY, ""),
    ]
    assert _ledger(cat, [_logged(20, first, rewatched), between]).runs[-1].kind == "rewatch"


def test_the_row_could_offer_a_rewatch_only_when_listed_or_with_story_left():
    """Anime 4, finished, rewatched after another anime: offerable only while listed. Anime 2's S1
    rewatched with S2 unwatched: story left, offerable unlisted."""
    cat = _franchise_catalogue()

    def rewatch_run(media_id, listings=()):
        led = _ledger(cat, [_logged(media_id, (T0, "completed", None), (T0 + 20 * DAY, "completed", None)),
                            _rating(10, T0 + 10 * DAY)], listings)
        return rc.offerable(cat, led, led.runs[-1])

    assert not rewatch_run(40)
    assert rewatch_run(40, [rc.ListingRow(40, 1, T0 + 15 * DAY, None)])
    assert rewatch_run(20)


def test_another_anime_between_a_pause_and_its_completion_makes_three_picks():
    cat = _franchise_catalogue()
    led = _ledger(cat, [_logged(40, (T0, "on_hold", 5), (T0 + 3 * DAY, "completed", 12)), _rating(10, T0 + DAY)])
    assert [(int(cat.anime_id[r.row]), r.kind) for r in led.runs] == [(4, "start"), (1, "start"), (4, "finish")]


def test_a_past_moment_reads_each_media_as_it_stood_then():
    """S1 of anime 2 paused, then dropped a week later: a candidate in between, none after."""
    cat = _franchise_catalogue()
    led = _ledger(cat, [_logged(20, (T0, "on_hold", 3), (T0 + 7 * DAY, "dropped", 3))])

    def candidate(t):
        return cat.row_of[2] in rc._moment(cat, led, t, None, {None: 0}, now=False).C

    assert candidate(T0 + DAY) and not candidate(T0 + 8 * DAY)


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
    dropped side story drops nothing. The anime page's reason for a left-out anime agrees: one
    that is a candidate was left out waiting, one that is not says why."""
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
    reason = not_ranked(True, True, False, _rated_state(counts) if statuses else None)
    assert (reason == "waiting") is expected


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
    """Under None, anything the watchlist would call Hot goes to the hot tier: an airing season
    even in its finale week, or, read off the whole main story of an unlisted anime, a season due
    next season. A listed rewatch whose sequel has not landed is Waiting, and never shown. What
    reads hot, and why and when it ends, is the same whatever the level."""
    media = [
        _media(10, 1, airing=True, aired_from=date(2026, 7, 13), aired_to=date(2026, 10, 4)),
        _media(20, 2), _media(21, 2, unaired=True, year=2026, season="Fall"),
        _media(30, 3, aired_to=date(2026, 3, 20)),
        _media(40, 4), _media(41, 4, unaired=True, year=2028, season="Winter"),
    ]
    cat = _catalogue([_star(a, [float(a)]) for a in (1, 2, 3, 4)], media)
    rewatch = [rc.ListingRow(40, 1, T0 - DAY, None), rc.ListingRow(41, 1, T0 - DAY, None)]
    led = _ledger(cat, [_rating(40, T0 - 30 * DAY)], rewatch)
    assert {t.anime_id for t in rc.rank(cat, led, T0, level="none").tiles if not t.held} == {3}
    assert {t.anime_id for t in rc.rank(cat, led, T0).tiles} == {1, 2, 3}
    hot, none = rc.rank(cat, led, T0).hot_anime, rc.rank(cat, led, T0, level="none").hot_anime
    assert {a: r for a, (r, _) in hot.items()} == {a: r for a, (r, _) in none.items()} == {1: ("airing",), 2: ("soon",)}
    assert hot[1][1] == none[1][1] == rc._day(T0) + 3 and hot[2][1] == math.inf  # nothing of anime 2 airs


def test_a_listed_unaired_sequel_leaves_the_aired_season_a_candidate():
    """With only an unannounced sequel listed, the list commits to nothing yet, so the verdict
    reads the awaited story like an unlisted anime's: the aired season left is ready, not
    Waiting on the sequel."""
    media = [_media(10, 1, year=2020), _media(11, 1, year=2021), _media(12, 1, unaired=True, year=None, season=None)]
    cat = _catalogue([_star(1, [0.0])], media)
    led = _ledger(cat, [_rating(10, T0 - 30 * DAY)], [rc.ListingRow(12, 1, T0 - DAY, None)])
    assert [t.anime_id for t in rc.rank(cat, led, T0).tiles] == [1]


def test_an_unstarted_retelling_is_in_the_story_only_once_listed():
    """An airing show with a remake due next season is hot for airing alone, so the level that
    leaves a due season out still takes it. The user listing the remake makes it a season they
    wait for, though a list with nothing aired is read over the awaited story. The second anime, a
    sequel due, shows the level holds a due season back."""
    media = [
        _media(10, 1, year=2020), _media(11, 1, airing=True, aired_from=date(2026, 7, 1)),
        _media(12, 1, unaired=True, year=2027, awaited=False),
        _media(20, 2), _media(21, 2, unaired=True, year=2027),
    ]
    cat = _catalogue([_star(1, [0.0]), _star(2, [1.0])], media)

    def read(listing):
        return {t.anime_id: (t.hot, t.held) for t in rc.rank(cat, _ledger(cat, [], listing), T0, level="airing").tiles}

    assert read([]) == {1: (("airing",), False), 2: (("soon",), True)}
    assert read([rc.ListingRow(12, 1, T0 - DAY, None)])[1] == (("airing", "soon"), True)


@pytest.mark.parametrize("awaited", [True, False], ids=["sequel", "remake"])
def test_a_premiere_date_passed_while_unaired_starts_nothing(awaited):
    """MAL can list an entry as not yet aired past its date. It is nothing to watch yet: whoever
    finished the rest is offered nothing, listing it alone plans nothing, and picking the anime
    fresh doesn't commit to it."""
    media = [_media(10, 1, year=2020), _media(11, 1, unaired=True, year=2026, aired_from=date(2026, 9, 1), awaited=awaited)]
    cat = _catalogue([_star(1, [0.0])], media)
    assert rc.rank(cat, _ledger(cat, [_rating(10, T0 - 30 * DAY)]), T0).tiles == []
    assert not rc.state(cat, T0, *NO_RATINGS, np.array([cat.position_of[11]])).planned[0]
    assert rc.state(cat, T0, *NO_RATINGS).hours[0] == cat.hours[cat.position_of[10]]


def test_each_hot_level_admits_a_subset_of_the_one_before():
    """Over anime ending 1, 3, 7 and 8 days after T0, each on a window's edge, one whose end date
    passed while it still reads airing, one airing undated, one with a season due next season and
    one ready, each level ranks exactly its set with the rest and holds the others back."""
    airing = {"airing": True, "aired_from": date(2026, 7, 1)}
    ending = {1: 1, 2: 3, 7: 7, 8: 8}  # anime → days after T0
    media = [
        *(_media(10 * a, a, aired_to=date(2026, 10, 1) + timedelta(days=k), **airing) for a, k in ending.items()),
        _media(30, 3, aired_to=date(2026, 9, 28), **airing), _media(40, 4, **airing),
        _media(50, 5), _media(51, 5, unaired=True, year=2026, season="Fall"), _media(60, 6),
    ]
    cat = _catalogue([_star(a, [float(a)]) for a in range(1, 9)], media)
    led = _ledger(cat, [])
    admitted = {
        "all": set(range(1, 9)), "airing": {1, 2, 3, 4, 6, 7, 8}, "finale_7_days": {1, 2, 3, 6, 7},
        "finale_3_days": {1, 2, 3, 6}, "finale_1_day": {1, 3, 6}, "none": {6},
    }
    assert {level: {t.anime_id for t in rc.rank(cat, led, T0, level=level).tiles if not t.held} for level in admitted} == admitted


def test_the_hold_names_what_holds_an_anime_hot():
    """Readiness reads hot where `_hold` finds a blocker, and the blockers say why: a season
    airing, one due next season, both, or the franchise's airing main story alone, which a
    standalone selection is never held by."""
    key = rc.next_season_key(T0)
    aired, airing = rc.ReadyItem(True, "aired", None, None, 3600), rc.ReadyItem(True, "airing", None, None, 3600)
    soon = rc.ReadyItem(True, "unaired", key, None, None)

    def held(items, franchise_airing=False, upcoming=None):
        blockers, _ = rc._hold(items, franchise_airing, upcoming, key)
        return None if blockers is None else (blockers.reasons, blockers.airing, blockers.franchise)

    assert held([aired]) is None
    assert held([aired, airing]) == (("airing",), (1,), False)
    assert held([aired, soon]) == (("soon",), (), False)
    assert held([airing, soon]) == (("airing", "soon"), (0,), False)
    assert held([aired], franchise_airing=True) == (("airing",), (), True)
    assert held([aired], upcoming=key) == (("soon",), (), False)
    assert held([rc.ReadyItem(True, "aired", None, None, rc.STANDALONE_SECONDS)], franchise_airing=True) is None


def test_a_hot_anime_with_nothing_to_start_now_waits():
    """Season one watched and listed again beside a sequel due next season: the watchlist
    calls it Hot, but all there is to start now is the rewatch, months early — so it is no
    candidate until the sequel airs."""
    media = [_media(10, 1, year=2026, season="Summer"), _media(11, 1, unaired=True, year=2027, season="Winter")]
    cat = _catalogue([_star(1, [0.0])], media)
    listing = [rc.ListingRow(10, 1, T0 - DAY, None), rc.ListingRow(11, 1, T0 - DAY, None)]
    led = _ledger(cat, [_rating(10, T0 - 30 * DAY)], listing)
    items = [cat.ready[cat.position_of[m]]._replace(watch_status=s) for m, s in ((10, "completed"), (11, None))]
    assert rc.readiness(items, False, None, rc.next_season_key(T0))[0] == "hot"
    assert rc.rank(cat, led, T0).tiles == []


def test_the_franchise_signals_reach_the_verdict():
    """A listed season is Hot when the franchise has an unlisted season airing — the signal
    the watchlist's own query computes, dropped seasons already excused — and that season's
    finale is the one the finale levels read."""
    airing_season = _media(11, 1, year=2026, airing=True, aired_from=date(2026, 7, 1), aired_to=date(2026, 10, 4))
    cat = _catalogue([_star(1, [0.0])], [_media(10, 1), airing_season])
    listing = [rc.ListingRow(10, 1, T0 - DAY, None)]
    airing = _ledger(cat, [], listing, franchise={1: (True, None)})
    quiet = _ledger(cat, [], listing, franchise={1: (False, None)})
    assert [(t.held, t.hot) for t in rc.rank(cat, airing, T0, level="none").tiles] == [(True, ("airing",))]
    assert [(t.held, t.hot) for t in rc.rank(cat, quiet, T0, level="none").tiles] == [(False, ())]
    assert rc.rank(cat, airing, T0).hot_anime == {1: (("airing",), rc._day(T0) + 3)}
    # A second airing season, undated: the latest finale is unknown, unless the user dropped it.
    undated = _media(12, 1, year=2026, airing=True, aired_from=date(2026, 7, 1))
    cat = _catalogue([_star(1, [0.0])], [_media(10, 1), airing_season, undated])
    both = _ledger(cat, [], listing, franchise={1: (True, None)})
    dropped = _ledger(cat, [_rating(12, T0 - DAY, "dropped")], listing, franchise={1: (True, None)})
    assert rc.rank(cat, both, T0).hot_anime[1][1] == math.inf
    assert rc.rank(cat, dropped, T0).hot_anime[1][1] == rc._day(T0) + 3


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
    verdict, _ = rc.readiness(items, case.get("franchise_airing", False), upcoming, rc.next_season_key(_NOW))
    assert verdict == case["expected"]


def test_next_season_rolls_fall_into_winter():
    assert rc.next_season_key(datetime(2026, 11, 15, tzinfo=UTC).timestamp()) == _key("Winter", 2027)


@pytest.mark.parametrize(("media", "days"), [
    # Airing without MAL's end date: undated, though a week per episode would put its finale four
    # days ahead.
    ({"airing": True, "aired_from": date(2026, 7, 20), "episodes": 12}, "airing"),
    # MAL's end date weeks ahead: out of the clock's reach.
    ({"airing": True, "aired_from": date(2026, 9, 20), "aired_to": date(2026, 10, 20)}, "airing"),
    # Four days ahead: on the clock, read as finale day (`_finale_fade` weighs the days before).
    ({"airing": True, "aired_from": date(2026, 7, 20), "aired_to": date(2026, 10, 5)}, 0),
    # MAL's end date passed while its status still reads airing: dated all the same.
    ({"airing": True, "aired_from": date(2026, 7, 20), "aired_to": date(2026, 9, 25)}, 6),
    # Finished ten days ago.
    ({"aired_to": date(2026, 9, 21)}, 10),
    # No dates at all.
    ({}, "unknown"),
])
def test_freshness_runs_from_the_finale_not_the_start(media, days):
    """The finale clock is log(days since + 8), a finale within the week ahead at finale day; one
    further ahead, or none at all, is off it."""
    cat = _catalogue([_star(1, [0.0])], [_media(10, 1, **media)])
    finale = rc.state(cat, T0, *NO_RATINGS).finale
    u = rc._finale_u(finale, T0)
    assert math.isnan(u[0]) != isinstance(days, int)
    if isinstance(days, int):
        assert u[0] == pytest.approx(math.log(days + 8))


@pytest.mark.parametrize(("parts", "finale"), [
    ([{"aired_to": date(2013, 11, 23)}, {"year": 2016}], None),
    # Started first, ended last.
    ([{"year": 1995, "ended_in": 2002}, {"aired_to": date(1998, 7, 1)}], None),
    ([{"year": 2010}, {"aired_to": date(2013, 11, 23)}], date(2013, 11, 23)),
    # A date wins within its year, January 1st included, and over a part without even a year.
    ([{"aired_to": date(2013, 1, 1)}, {"year": 2013}], date(2013, 1, 1)),
    ([{"aired_to": date(2013, 11, 23)}, {"year": None}], date(2013, 11, 23)),
])
def test_a_part_that_ended_in_a_later_year_leaves_the_anime_undated(parts, finale):
    cat = _catalogue([_star(1, [0.0])], [_media(10 + i, 1, **part) for i, part in enumerate(parts)])
    read = rc.state(cat, T0, *NO_RATINGS).finale[0]
    assert math.isnan(read) if finale is None else read == (finale - rc.EPOCH).days


def test_the_finale_clock_reads_back_in_days():
    """`finale_days` undoes `_finale_u`, so the prior's steps and the audit's bands cut at the days."""
    assert rc.finale_days(rc._finale_u(np.array([rc._day(T0) - 45.0]), T0))[0] == pytest.approx(45)


# --- The ranking ----------------------------------------------------------------------------------------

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
    tally = rc._Tally([2.0, 1.0], 2.0, capacity=60)
    assert tally.lam().tolist() == [2.0, 1.0]
    for _ in range(59):
        tally.record()
    tally.record(np.array([1.0, 0.0]), np.array([0.5, 0.5]))
    assert tally.lam().tolist() == pytest.approx([(1 + 4) / (0.5 + 2), 2 / (0.5 + 2)])
    old = rc._Tally([1.0, 1.0], 2.0, capacity=60)
    old.record(np.array([1.0, 0.0]), np.array([0.5, 0.5]))
    for _ in range(59):
        old.record()
    imported = (np.array([1.0, 0.0]), np.array([0.5, 0.5]))
    fresh = rc._Tally([1.0, 1.0], 2.0, capacity=60)
    assert old.lam().tolist() == pytest.approx(fresh.lam(imported).tolist())
    assert old.lam()[0] == pytest.approx((0.25 + 2) / (0.125 + 2))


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


def test_the_heading_comes_from_the_family_lifting_most():
    """Genre and galaxy together outweigh the stronger watchlist line, so the heading is taste's
    strongest line, not the strongest line; a line pulling down counts for no family."""
    line = lambda concept, multiplier: rc.Line(concept, multiplier, {}, None)  # noqa: E731
    lines = (line("watchlist", 3.9), line("finale", 2.6), line("genre", 2.2), line("galaxy", 1.95), line("mal", 0.2))
    assert rc._heading(lines) == "genre"
    assert rc._heading((line("watchlist", 3.9), line("genre", 2.2), line("favourite", 0.5))) == "watchlist"
    assert rc._heading((line("mal", 0.2),)) is None


def test_a_new_user_gets_new_but_not_bad_with_three_verdicts():
    """With nothing picked, the site rank orders the catalogue: a Top 1% anime is likelier than a
    random one and lifted ×1.43 by its MAL line, so Recommended; a Top 60% one is merely ranked;
    the unscored one is over ten times less likely than a random pick. Every tile is unlisted
    alike, so no watchlist line shows."""
    cat = _verdict_catalogue()
    tiles = rc.rank(cat, _ledger(cat, []), T0).tiles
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
    tiles = {t.anime_id: t for t in rc.rank(cat, _ledger(cat, []), T0).tiles}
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
    rank = {t.anime_id: t.rank for t in rc.rank(cat, _ledger(cat, [], listing), T0).tiles}
    assert rank[2] < rank[1] < rank[3]
    assert rank[5] < rank[4] < rank[6]


def test_a_users_own_picks_lift_the_genre_they_pick():
    """Three natural picks of an Isekai among mostly dramas: the Isekai left outrank their drama
    twins, each with a genre line naming it."""
    stars = [_star(a, [float(a)], genres=("Isekai",) if a <= 6 else ("Drama",)) for a in range(1, 31)]
    cat = _catalogue(stars, [_media(a * 10, a) for a in range(1, 31)])
    tiles = rc.rank(cat, _ledger(cat, _days((10, 30), (20, 20), (30, 10))), T0).tiles
    assert {t.anime_id for t in tiles[:3]} == {4, 5, 6}
    genre = next(ln for ln in tiles[0].lines if ln.concept == "genre")
    assert genre.facts == {"genres": ["Isekai"]} and genre.multiplier > 1.2


def test_the_evidence_counts_in_picks_with_a_nested_prior_centred():
    """Three fresh starts among the last ten: the continuation factor holds three picks against
    three expected, and the fresh finale curve as many once its kernel's mass is divided out. That
    curve's prior is centred over now's candidates, which all sit at one finale age, so it reads ×1
    there."""
    finale = date(2023, 3, 20)
    media = [_media(a * 10, a, aired_from=date(2023, 1, 1), aired_to=finale) for a in range(1, 9)]
    cat = _catalogue([_star(a, [float(a)]) for a in range(1, 9)], media)
    evidence = rc.rank(cat, _ledger(cat, _days((10, 30), (20, 20), (30, 10))), T0).evidence
    for factor in ("continuation", "finale_fresh"):
        assert (evidence[factor].obs.sum(), evidence[factor].exp.sum()) == pytest.approx((3, 3))
    fresh = evidence["finale_fresh"]
    u = math.log(rc._day(T0) - (finale - rc.EPOCH).days + 8)
    assert math.exp(np.interp(u, fresh.at, np.log(fresh.prior))) == pytest.approx(1)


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
    m = rc._replay(cat, led, T0)[0]
    at = {int(cat.anime_id[r]): i for i, r in enumerate(m.M.C.tolist())}
    assert m.eligible[at[2]] and not m.eligible[at[1]]
    assert m.static["momentum"][at[1]] == 0.0
    assert rc._facts(at[1], "continuation", m, cat, 0.5) == {"continues": True}
    assert rc._facts(at[2], "continuation", m, cat, 0.5) == {"continues": True, "last_watched_ago": 2}


def test_release_and_finale_count_runs_since_on_the_run_clock():
    """Each facet is visited on some picks only — release and the fresh finale on fresh starts,
    the sequel finale on continuations — so its runs since counts every run between, not its
    own visits: anime 1's second season was picked two runs ago, the last fresh start one. Every
    finale is years back, so each pick visits the candidate's."""
    old = {"aired_to": date(2020, 1, 1)}
    media = [_media(10, 1, **old), _media(11, 1, year=2025, **old), *(_media(10 * a, a, **old) for a in range(2, 10))]
    cat = _catalogue([_star(a, [float(a)]) for a in range(1, 10)], media)
    ratings = _days((10, 20), *((10 * a, 20 - a) for a in range(2, 8)), (11, 5), (80, 3))
    m = rc._replay(cat, _ledger(cat, ratings), T0)[0]
    assert [int(cat.anime_id[r]) for r in m.M.C.tolist()] == [9]
    since = {f: m.due_top[f][1].tolist() for f in ("release", "finale_fresh", "finale_sequel")}
    assert since == {"release": [1.0], "finale_fresh": [1.0], "finale_sequel": [2.0]}


@pytest.mark.parametrize(("ended_in", "since"), [(2021, 2.0), (2019, 1.0)])
def test_a_pick_that_was_no_candidate_visits_only_a_dated_finale(ended_in, since):
    """Anime 10, side stories alone and so never a candidate, is the last pick: one part ended on a
    day in 2020, MAL gives the other's end as a year. A later year leaves the pick no finale to
    visit, so the last visit is the pick before."""
    old = {"aired_to": date(2020, 1, 1)}
    media = [
        *(_media(10 * a, a, **old) for a in range(1, 10)),
        _media(100, 10, main=False, **old), _media(101, 10, main=False, ended_in=ended_in),
    ]
    cat = _catalogue([_star(a, [float(a)]) for a in range(1, 11)], media)
    m = rc._replay(cat, _ledger(cat, _days(*((10 * a, 20 - a) for a in range(1, 9)), (100, 3), (101, 3))), T0)[0]
    assert [int(cat.anime_id[r]) for r in m.M.C.tolist()] == [9]
    assert m.due_top["finale_fresh"][1].tolist() == [since]


@pytest.mark.parametrize("bw", [0.5, 40.0])
def test_the_last_visit_within_a_width_is_the_pairwise_tests(bw):
    """`_last_within` against the pairwise test: the last visit, in append order, whose value is
    within ±bw. Values on a grid of bw/2 put many visits exactly on a window's edge and tie
    others; runs repeat, and a NaN is within nothing."""
    rng = np.random.default_rng(7)
    for v in (0, 1, 2, 3, 5, 8, 33, 100):
        pu = rng.integers(0, 40, v) * bw / 2
        pj = np.sort(rng.integers(0, 60, v))
        u = np.r_[rng.integers(-4, 44, 300) * bw / 2, rng.uniform(-bw, 21 * bw, 100), np.nan]
        brute = [next((pj[k] for k in reversed(range(v)) if abs(x - pu[k]) <= bw), -1) for x in u]
        assert rc._last_within(u, pu, pj, bw).tolist() == brute, v


def test_taste_reads_neutral_on_a_continuation():
    """A continuation's kind was decided when its first part started: genre, galaxy, MAL and
    release read ×1 on it, and the fresh finale curve too, while its own kind's curve applies."""
    cat = _franchises()
    m = rc._replay(cat, _ledger(cat, _days((10, 300), (20, 100), (30, 20))), T0)[0]
    fresh_side = ("genre", "sector", "region", "mal", "release", "finale_fresh")
    for f in fresh_side:
        assert not m.static[f][m.cont].any(), f
    assert m.static["genre"][~m.cont].any() and m.static["mal"][~m.cont].any()
    assert not m.static["finale_sequel"][~m.cont].any()


def test_an_airing_or_undated_finale_is_no_reason():
    """A fresh start's finale curve reads ×1 on an airing or undated anime, one MAL gives only a
    year included, its static λ and its dueness alike, while a finished one reads its place on
    the curve (`_dated`). What it learns
    goes through the same scope, so this pins that too. Fresh starts only: off a continuation the
    sequel curve is ×1 already."""
    media = [
        _media(10, 1, airing=True, aired_from=date(2026, 9, 20), aired_to=date(2026, 12, 6)), _media(20, 2),
        _media(30, 3, aired_to=date(2026, 9, 21)), _media(40, 4, year=2026, season=None, premiere_day=date(2026, 1, 1)),
    ]
    cat = _catalogue([_star(a, [float(a)]) for a in (1, 2, 3, 4)], media)
    m = rc._replay(cat, _ledger(cat, []), T0)[0]
    airing, undated, finished, by_year = (m.M.C.tolist().index(cat.row_of[a]) for a in (1, 2, 3, 4))
    for i in (airing, undated, by_year):
        assert m.static["finale_fresh"][i] == 0 and m.due["finale_fresh"][i] == 0
    assert m.static["finale_fresh"][finished] != 0


def test_a_finale_ahead_fades_the_finale_day_lift_and_names_no_timing():
    """A finale k days ahead reads the finale-day lift × (1 − k/8), the same λ, since the clock
    clamps at finale day; ×1 at 8 days, off the clock. Only a finale already aired reads its
    dueness, and the line still names the real days ("ends in k days"). The picks before, all of
    finales years back while anime 9's months-old one went unpicked, give the never-visited
    finale window a dueness of its own."""
    old = {"aired_to": date(2020, 1, 1)}
    media = [*(_media(10 * a, a, **old) for a in range(1, 9)), _media(90, 9, aired_to=date(2026, 6, 1))]
    ahead = range(9)  # anime 10 + k: airing, its finale k days after T0
    media += [_media(100 + k, 10 + k, airing=True, aired_from=date(2026, 7, 1),
                     aired_to=date(2026, 10, 1) + timedelta(days=k)) for k in ahead]
    cat = _catalogue([_star(a, [float(a)]) for a in range(1, 10 + len(ahead))], media)
    m = rc._replay(cat, _ledger(cat, _days(*((10 * a, 20 - a) for a in range(1, 9)))), T0)[0]
    at = {k: m.M.C.tolist().index(cat.row_of[10 + k]) for k in ahead}
    finale_day = m.static["finale_fresh"][at[0]]
    assert finale_day != 0 and m.due["finale_fresh"][at[0]] != 0
    for k in range(1, 8):
        assert m.static["finale_fresh"][at[k]] == pytest.approx(finale_day * (1 - k / 8))
        assert m.due["finale_fresh"][at[k]] == 0 and rc._timing(at[k], "finale", m, cat) is None
        assert rc._facts(at[k], "finale", m, cat, 0.5)["days"] == -k
    assert m.static["finale_fresh"][at[8]] == 0 and m.due["finale_fresh"][at[8]] == 0


def test_a_sequel_finale_ahead_fades_alike():
    """The sequel curve fades as the fresh one does: a continuation whose next season ends 4 days
    ahead reads half the finale-day lift of one ending today. Anime 3's season, ended a year back,
    keeps the curve from centring flat. Its dueness gate shares its condition with the fresh
    curve's, but only the fresh facet's is tested: this curve learns only from continuation picks,
    so making its dueness read anything would take a sequel history in two windows."""
    ahead = {1: 0, 2: 4}  # anime → days its airing season ends after T0
    media = [m for a, k in ahead.items() for m in (
        _media(10 * a, a, aired_to=date(2025, 1, 1)),
        _media(10 * a + 1, a, airing=True, aired_from=date(2026, 7, 1), aired_to=date(2026, 10, 1) + timedelta(days=k)),
    )]
    media += [_media(30, 3, aired_to=date(2024, 1, 1)), _media(31, 3, aired_to=date(2025, 10, 1))]
    cat = _catalogue([_star(a, [float(a)]) for a in (1, 2, 3)], media)
    m = rc._replay(cat, _ledger(cat, _days((10, 30), (20, 29), (30, 28))), T0)[0]
    at = {a: m.M.C.tolist().index(cat.row_of[a]) for a in ahead}
    assert m.cont[at[1]] and m.cont[at[2]]
    finale_day = m.static["finale_sequel"][at[1]]
    assert finale_day != 0
    assert m.static["finale_sequel"][at[2]] == pytest.approx(finale_day * (1 - 4 / 8))


def test_a_finale_within_the_week_ahead_is_a_finale_day_chance():
    """A show ending within the week before MAL's end date is a finale-day chance and a pick of
    one a finale-day pick (why: docs/features/recommender.md, "The ranking"): anime 9, ending on
    the day the ranking is read and so ahead at every earlier pick, adds to the fresh finale
    curve's chances at finale day while unpicked; picked 2 days before its end date, it counts
    there."""
    media = [_media(10 * a, a, aired_to=date(2026, 9, 20)) for a in range(1, 6)]
    ending = _media(90, 9, airing=True, aired_from=date(2026, 7, 1), aired_to=date(2026, 10, 1))
    picks = _days(*((10 * a, 7 - a) for a in range(1, 5)))  # 6 to 3 days before T0

    def evidence(media, ratings):
        cat = _catalogue([_star(m.anime_id, [float(m.anime_id)]) for m in media], media)
        return rc._replay(cat, _ledger(cat, ratings), T0)[0].evidence["finale_fresh"]

    alone, beside = evidence(media, picks), evidence([*media, ending], picks)
    finale_day = int(np.argmin(np.abs(alone.at - math.log(8))))
    assert beside.exp[finale_day] > alone.exp[finale_day]
    np.testing.assert_allclose(beside.obs, alone.obs)
    picked = evidence([*media, ending], [*picks, _rating(90, T0 - 2 * DAY)])
    assert picked.obs.sum() == pytest.approx(alone.obs.sum() + 1)
    assert int(np.argmax(picked.obs - alone.obs)) == finale_day


def test_an_undated_start_is_no_reason():
    """Release reads ×1 on an anime with no start date, its static λ and its dueness alike, and
    picking one teaches it nothing: the dated 2024 show reads the same after an undated pick, and
    its clock still counts from the last dated start, two anime ago."""
    undated = {"year": None, "season": None}
    media = [*(_media(10 * a, a) for a in (1, 2, 3, 6)), _media(40, 4, year=2010), *(_media(10 * a, a, **undated) for a in (5, 7))]
    cat = _catalogue([_star(a, [float(a)]) for a in range(1, 8)], media)
    picks = _days((10, 40), (20, 30), (30, 20))
    before, after = (rc._replay(cat, _ledger(cat, picks + extra), T0)[0] for extra in ([], _days((50, 5))))
    at = {a: after.M.C.tolist().index(cat.row_of[a]) for a in (6, 7)}
    assert after.static["release"][at[7]] == 0 and after.due["release"][at[7]] == 0
    assert after.static["release"][at[6]] > 0
    assert after.static["release"][at[6]] == pytest.approx(before.static["release"][before.M.C.tolist().index(cat.row_of[6])])
    assert after.due_top["release"][1][at[6]] == 2


def test_the_import_learns_release_from_dated_anime_only():
    """An undated anime the import rated, or could have, adds nothing to release's O or E: both
    hold the one dated pick's mass, none of it where a missing date would land. The dated anime are
    old enough that their kernels lie whole on the grid (it ends at 0), so the sums hold all their
    mass and no tail reaches where an undated one would land."""
    media = [_media(10, 1, year=2000), _media(20, 2, year=None, season=None), _media(30, 3, year=1990)]
    cat = _catalogue([_star(a, [float(a)]) for a in (1, 2, 3)], media)
    rows = np.array([cat.row_of[1], cat.row_of[2]])
    picked, expected = rc._import_level(cat, rows, np.full(2, int(T0 // DAY) - 100))["release"]
    near_now = rc._grid["release"].g <= 20
    assert picked.sum() == pytest.approx(expected.sum()) and not picked[near_now].any() and not expected[near_now].any()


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
    top = rc.rank(cat, led, T0).tiles[0]
    assert top.anime_id == 5 and top.verdict == "recommended"
    assert [ln.facts for ln in top.lines if ln.concept == "next_part"] == [{"rate": pytest.approx(4 / 7)}]


@pytest.mark.parametrize("make", [_franchises, _franchise_catalogue])
def test_one_stars_continuation_is_the_catalogues(make):
    """`_continues` reads one star's media for what `state` reads over the catalogue, at every
    rating time, just before it and now: completed, paused and dropped seasons, a dropped side
    story and a season that aired only after the first was watched."""
    cat = make()
    statuses = {10: "completed", 20: "on_hold", 21: "completed", 22: "dropped", 30: "dropped", 31: "completed",
                40: "completed", 50: "completed"}
    ratings = [_rating(m, T0 - (400 - 30 * i) * DAY, s) for i, (m, s) in enumerate(statuses.items())
               if m in cat.position_of]
    led = _ledger(cat, ratings)
    seen = set()
    for T in sorted({*led.t.tolist(), *(led.t - 1).tolist(), T0}):
        _, rated, status, _ = rc._as_of(led, T, inclusive=True)
        whole = rc.state(cat, T, rated, status).continuation
        for row in range(len(cat.anime_id)):
            assert rc._continues(cat, led, T, row) == whole[row], (T, row)
            seen.add(bool(whole[row]))
    assert seen == {True, False}


def test_a_past_moment_finds_the_candidates_now_would():
    """A past moment tells waiting apart through the catalogue's answer for an untouched star,
    and must find what judging each candidate whole finds: an untouched airing season with its
    sequel announced waits; a started franchise and a listed rewatch wait on their statuses and
    their list, which the kept answer, read off the awaited story alone, would not see, and neither
    would it see a listed remake with nothing out."""
    media = [
        _media(10, 1, airing=True, aired_from=date(2026, 7, 13)), _media(11, 1, unaired=True, year=2027),
        _media(20, 2),
        _media(30, 3), _media(31, 3, airing=True, aired_from=date(2026, 7, 13)), _media(32, 3, unaired=True, year=2027),
        _media(40, 4), _media(41, 4, unaired=True, year=2027),
        _media(50, 5, airing=True, aired_from=date(2026, 5, 1)),
        _media(51, 5, unaired=True, year=2027, awaited=False),
    ]
    cat = _catalogue([_star(a, [float(a)]) for a in (1, 2, 3, 4, 5)], media)
    listing = [rc.ListingRow(m, 1, T0 - 50 * DAY, None) for m in (40, 41, 51)]
    led = _ledger(cat, [_rating(30, T0 - 40 * DAY), _rating(40, T0 - 60 * DAY)], listing)
    for t in (T0 - 30 * DAY, T0 - 120 * DAY, T0):
        past = rc._moment(cat, led, t, None, {None: 0}, now=False)
        assert past.C.tolist() == rc._moment(cat, led, t, None, {None: 0}, now=True).C.tolist(), t
    assert [int(cat.anime_id[r]) for r in past.C] == [2]
    assert cat.waits.tolist() == [True, False, False, False, False]


def test_an_untouched_star_waits_alike_in_every_season():
    """`Catalogue.waits` holds `something_to_watch` for one season, so the rule must give every
    season the same answer for a main story nobody touched: soon, later and tba wait alike."""
    media = [
        _media(10, 1, unaired=True, year=2026, season="Summer"), _media(20, 2, unaired=True, year=2027),
        _media(30, 3, unaired=True, year=None), _media(40, 4, airing=True), _media(50, 5),
    ]
    cat = _catalogue([_star(a, [float(a)]) for a in (1, 2, 3, 4, 5)], media)
    for next_key in (0, _key("Spring", 2026), _key("Summer", 2026), _key("Fall", 2026), _key("Winter", 2028)):
        assert cat.waits.tolist() == [
            not rc.something_to_watch([cat.ready[p] for p in ps], next_key) for ps in cat.awaited_of
        ], next_key
    assert cat.waits.tolist() == [True, True, True, False, False]


def test_the_list_is_empty_before_listed_from():
    """Replayed before the watchlist's history starts, today's list reads as empty: listed means
    not picked since, so it would read as a reason not to pick."""
    cat = _franchise_catalogue()
    led = rc.ledger(cat, [], [rc.ListingRow(10, 1, T0 - 10 * DAY, None)], listed_from=T0)
    assert not rc.listing(cat, led, T0 - DAY)[1].any()
    assert rc.listing(cat, led, T0)[1].any()


def test_the_entry_age_starts_where_the_stretch_says():
    """A stretch keeps the age its entry had (`listings_from_log`), not the age of the change
    that opened it."""
    cat = _franchise_catalogue()
    led = _ledger(cat, [], [rc.ListingRow(10, 3, T0 - DAY, None, None, T0 - 10 * DAY)])
    assert rc.listing(cat, led, T0)[2][cat.media_row[cat.position_of[10]]] == T0 - 10 * DAY


def test_an_anime_reads_its_best_entry_whole():
    """Its priority, list and entry age all come from its best entry: a lower-priority part listed
    later doesn't make a long-wanted anime read as freshly listed."""
    cat = _franchise_catalogue()
    led = _ledger(cat, [], [rc.ListingRow(20, 1, T0 - 10 * DAY, None, 7), rc.ListingRow(21, 3, T0 - DAY, None, 8)])
    _, priority, age_from, tag_of = rc.listing(cat, led, T0)
    r = cat.row_of[2]
    assert (priority[r], age_from[r], tag_of[r]) == (1, T0 - 10 * DAY, 7)


def test_a_line_holds_ids_for_what_can_be_renamed():
    """The list and the galaxy groups go by id, for the reading to name: a list can be renamed
    and a group named after the fact."""
    cat = _hot_catalogue()
    led = _ledger(cat, [], [rc.ListingRow(30, 1, T0 - DAY, None, 7)])
    tile = next(t for t in rc.rank(cat, led, T0).tiles if t.anime_id == 3)
    assert [ln.facts for ln in tile.lines if ln.concept == "watchlist"] == [{"priority": 1, "list_id": 7, "listed_ago": 0}]
    m = rc._replay(cat, led, T0)[0]
    i = m.M.C.tolist().index(cat.row_of[3])
    assert rc._facts(i, "galaxy", m, cat, 0.5) == {"sector_id": 1, "region_id": 3}


def test_every_line_reads_into_its_schema_line():
    """Every concept's facts and every facet's timing, stored and read into names, validate as
    their schema line and hold no key it would drop: a fact renamed on one side alone would
    otherwise read None in silence. Every dueness is set past the floor so each facet's timing
    is written, carrying its concept's dueness alone as its multiplier."""
    cat = _hot_catalogue(genres=("Comedy",))
    led = _ledger(cat, [], [rc.ListingRow(30, 1, T0 - DAY, None, 7)])
    m = rc._replay(cat, led, T0)[0]
    m = m._replace(due={f: np.ones_like(v) for f, v in m.due.items()})
    i = m.M.C.tolist().index(cat.row_of[3])
    schema = {typing.get_args(line.model_fields["concept"].annotation)[0]: line
              for line in typing.get_args(typing.get_args(ReasonLine)[0])}
    timed = set()
    for concept in rc.CONCEPTS:
        line = rc.Line(concept, 1.0, rc._facts(i, concept, m, cat, 0.5), rc._timing(i, concept, m, cat))
        read = named(_stored(line), {7: "List"}, {1: "Sector", 3: "Region"}, {})
        assert set(read) <= set(schema[concept].model_fields), concept
        schema[concept].model_validate(read)
        if line.timing:
            assert set(line.timing) <= set(Timing.model_fields), concept
            assert line.timing["multiplier"] == pytest.approx(math.exp(sum(rc.CONCEPT[f] == concept for f in rc.DUE)))
            timed.add(concept)
    assert timed == {rc.CONCEPT[f] for f in rc.DUE}


def _hot_catalogue(genres=()):
    """Anime 1 airing and 2 with a season due next season: both hot. Anime 3 finished."""
    media = [
        _media(10, 1, airing=True, aired_from=date(2026, 7, 13)),
        _media(20, 2), _media(21, 2, unaired=True, year=2026, season="Fall"),
        _media(30, 3, aired_to=date(2026, 3, 20)),
    ]
    return _catalogue([_star(a, [float(a)], genres=genres) for a in (1, 2, 3)], media)


def test_hot_anime_follow_the_rest_under_none():
    """Listed high, airing anime 1 outscores the rest: first under All, behind the anime that
    isn't hot under None, where every hot tile is held back."""
    cat = _hot_catalogue()
    led = _ledger(cat, [], [rc.ListingRow(10, 1, T0 - DAY, None)])
    on, off = rc.rank(cat, led, T0).tiles, rc.rank(cat, led, T0, level="none").tiles
    assert on[0].anime_id == 1
    assert off[0].anime_id == 3
    assert {t.anime_id for t in off if t.held} == {1, 2}
    assert not any(t.held for t in on)


# --- A kept past ----------------------------------------------------------------------------------

N_RUNS = 30


@pytest.fixture
def short_window(monkeypatch):
    """A short window, so `N_RUNS` runs reach past what a kept past holds one by one; and a count
    of the moments a replay scores, which a resume must cut to what changed."""
    monkeypatch.setattr(rc, "RECENT_RUNS", (2, 5))
    moments = []
    scored = rc._moment

    def counted(*args, **kwargs):
        moments.append(args[2])
        return scored(*args, **kwargs)

    monkeypatch.setattr(rc, "_moment", counted)
    return moments


def _picked_daily():
    """`N_RUNS` anime finished one a day, each its own run; a few more never picked. Genres,
    lists and years vary so every tally sees picks, and every timing differs between anime."""
    anime = range(1, N_RUNS + 6)
    media = [_media(10 * a, a, episodes=4 + a % 9, year=1996 + 4 * (a % 7)) for a in anime]
    cat = _catalogue([_star(a, [float(a)], sector=1 + a % 3, genres=(("Drama", "Isekai", "Romance")[a % 3],))
                      for a in anime], media)
    ratings = _days(*((10 * a, N_RUNS + 1 - a) for a in range(1, N_RUNS + 1)))
    listings = [rc.ListingRow(10 * a, 1 + a % 3, T0 - (N_RUNS + 5) * DAY, T0 - (N_RUNS + 1 - a) * DAY, a % 2)
                for a in range(1, N_RUNS + 1)]
    return cat, ratings, listings


def _kept_at(cat, ratings, listings, runs):
    """The past an earlier ranking kept, when only the first `runs` anime were finished."""
    then = T0 - (N_RUNS - runs) * DAY - DAY / 2
    led = _ledger(cat, ratings[:runs], [x for x in listings if x.since < then])
    kept = rc.Resume.from_bytes(rc.rank(cat, led, then).kept.to_bytes())
    assert kept is not None
    return kept


@pytest.mark.parametrize("cached", [1, 4, 5, 6, 10, 11, 19, 20, 21, 29])
def test_a_resumed_ranking_is_the_full_replay(short_window, cached):
    """Resumed from a past kept at any point, the ranking and the past it keeps in turn are the
    full replay's exactly, and only the runs since and now are scored."""
    cat, ratings, listings = _picked_daily()
    kept = _kept_at(cat, ratings, listings, cached)
    led = _ledger(cat, ratings, listings)
    full = rc.rank(cat, led, T0)
    short_window.clear()
    resumed = rc.rank(cat, led, T0, kept=kept)
    assert resumed.tiles == full.tiles
    assert len(short_window) == N_RUNS - cached + 1
    again = rc.rank(cat, led, T0, kept=resumed.kept)
    assert again.tiles == full.tiles
    assert again.kept is resumed.kept  # nothing changed since: kept as it is


def _dropped(back):
    """The rating of the run `back` runs before the last, deleted."""
    def edit(ratings, listings):
        k = N_RUNS - 1 - back
        return ratings[:k] + ratings[k + 1:], listings
    return edit


def _unlisted_early(ratings, listings):
    """The last anime taken off the list four days before it was picked rather than as it was:
    the runs stay, and the last four read a different list — the one picked that day too, since a
    list change counts from its own instant."""
    *rest, last = listings
    return ratings, [*rest, last._replace(until=T0 - 4 * DAY)]


@pytest.mark.parametrize(("edit", "replayed"), [
    (_dropped(0), 1), (_dropped(4), 5), (_dropped(5), N_RUNS), (_unlisted_early, 5),
], ids=["last-run", "edge-of-reach", "past-reach", "list-only"])
def test_an_edit_replays_from_the_edit_within_the_window(short_window, edit, replayed):
    """An edit within the window's reach replays from the first run it reaches; one further
    back, in full. Either way the ranking is the full replay's."""
    cat, ratings, listings = _picked_daily()
    kept = rc.rank(cat, _ledger(cat, ratings, listings), T0).kept
    edited = _ledger(cat, *edit(ratings, listings))
    full = rc.rank(cat, edited, T0)
    short_window.clear()
    resumed = rc.rank(cat, edited, T0, kept=kept)
    assert resumed.tiles == full.tiles
    assert len(short_window) == replayed


def test_a_new_list_replays_in_full(short_window):
    """A list the kept past has no class for changes its shape."""
    cat, ratings, listings = _picked_daily()
    kept = rc.rank(cat, _ledger(cat, ratings, listings), T0).kept
    led = _ledger(cat, ratings, [*listings, rc.ListingRow(10 * (N_RUNS + 1), 1, T0 - DAY / 2, None, 9)])
    full = rc.rank(cat, led, T0)
    short_window.clear()
    assert rc.rank(cat, led, T0, kept=kept).tiles == full.tiles
    assert len(short_window) == N_RUNS + 1


def test_a_past_another_version_kept_is_none(short_window):
    """A past kept under another version of the model keeps nothing: its layout may differ, so
    the next ranking replays in full."""
    cat, ratings, listings = _picked_daily()
    blob = rc.rank(cat, _ledger(cat, ratings, listings), T0).kept.to_bytes()

    with np.load(io.BytesIO(blob)) as z:
        older = io.BytesIO()
        np.savez_compressed(older, **({k: z[k] for k in z.files} | {"version": np.array("0-older")}))
    assert rc.Resume.from_bytes(blob) is not None
    assert rc.Resume.from_bytes(older.getvalue()) is None


def test_the_version_names_no_address():
    """`version` hashes every constant's repr, so one naming an object's address would change it
    at every boot and throw each stored ranking and kept past away."""
    assert not [k for k, v in vars(rc).items() if k.isupper() and " at 0x" in repr(v)]
