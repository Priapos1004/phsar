"""`recommender_audit` on hand-built rankings and evidence: what the nightly refresh reports across
users."""

import math
from types import SimpleNamespace

import numpy as np
import pytest

from app.daos.recommendation_dao import ROW
from app.schemas import admin_schema
from app.services import recommender_audit as ra
from app.services import recommender_compute as rc

pytestmark = pytest.mark.nodb


def _tile(anime, verdict="recommended", held=False):
    return rc.Tile(anime, 0, verdict, held, None, ())


def _ranking(tiles=(), evidence=None, binge=(0, 0)):
    return rc.Ranking(list(tiles), None, evidence or {}, (*binge, 0.6), {})  # type: ignore[arg-type]  # no past kept


def _user(group="quiet", turnover=0, rbo=1.0, priors=None, binge=(0, 0), picks=()):
    return ra.UserAudit(group, turnover, 0, rbo, priors or {}, binge, list(picks))


def test_rank_biased_overlap_weighs_the_top_most():
    order = list(range(1, 301))
    assert ra.rbo(order, order) == pytest.approx(1)
    assert ra.rbo(order, [-a for a in order]) == 0
    top = [2, 1, *order[2:]]
    lower = [*order[:19], order[20], order[19], *order[21:]]
    assert ra.rbo(order, top) < ra.rbo(order, lower) < 1
    assert ra.rbo([1, 2, 3], [1, 2, 3]) == pytest.approx(1)  # a short ranking unchanged reads alike too
    assert ra.rbo([], []) is None


def test_turnover_counts_anime_new_to_the_row_and_verdicts_change_only_where_both_rank():
    """The row is the Recommended outside the hot tier, the first `ROW`: anime 1 moving into the hot
    tier and anime 2 turning ranked leave it, so the one past the old row's end and the new one enter
    it. The hot move is no verdict change, and the new anime has none to change."""
    before = [(a, "recommended", False) for a in range(1, ROW + 2)]
    after = [_tile(1, held=True), _tile(2, "ranked"), *(_tile(a) for a in range(3, ROW + 2)), _tile(ROW + 5)]
    audit = ra.audit("active", before, _ranking(after), [])
    assert (audit.group, audit.turnover, audit.verdict_changes) == ("active", 2, 1)


def _finale(obs, exp, centring=1.2):
    """A fresh finale curve with one grid point per band, 30 and 31 days either side of the first
    edge, its prior the steps centred."""
    prior = np.array([4.0, 2.0, 1.0, 0.7]) * centring
    at = np.log(np.array([30.0, 31.0, 200.0, 1000.0]) + 8)
    return {"finale_fresh": rc.Evidence(np.array(obs, dtype=float), np.array(exp, dtype=float), prior, at)}


def test_the_priors_count_the_users_their_prior_predicts_a_pick_for():
    """Each band's prior is the centred one users shrink toward, weighted by every user's evidence,
    beside the prior as the constants write it. Its picks count from the users whose prior predicts
    one there, pooled and as the range of their own: the first user's half an expected pick at ×4.8 predicts
    2.4, the second's tenth 0.48, which leaves them out. A band without evidence reads none; the
    binge rate counts from the events its 60% predicts one straight on in."""
    users = [
        ra.audit("quiet", [], _ranking(evidence=_finale([3, 0, 0, 1], [0.5, 1, 0, 1]), binge=(10, 8)), []),
        ra.audit("quiet", [], _ranking(evidence=_finale([0, 1, 0, 0], [0.1, 0, 0, 1]), binge=(1, 0)), []),
        ra.audit("unknown", [], _ranking(binge=(0, 0)), []),
    ]
    priors = ra.summarize(users)["priors"]
    bands = {c["label"]: c for c in priors["classes"]}
    assert list(bands) == ["≤ 30", "31–90", "91–365", "> 365"]
    assert bands["≤ 30"] == {
        "factor": "finale_fresh", "label": "≤ 30", "prior": 4.8, "written": [4.0], "pooled": 6,
        "own": {"min": 6, "max": 6}, "users": 1,
    }
    assert bands["91–365"] == {
        "factor": "finale_fresh", "label": "91–365", "prior": None, "written": [1.0], "pooled": None,
        "own": None, "users": 0,
    }
    assert priors["binge"] == {"prior": 0.6, "pooled": 0.8, "own": {"min": 0.8, "max": 0.8}, "users": 1}


def test_the_summary_reads_as_the_admin_overview_types_it():
    """The audit writes plain dicts that the Overview validates against its schema, so a field one
    side renames fails here rather than as a 500 after the next nightly refresh."""
    user = ra.audit("quiet", [], _ranking(evidence=_finale([3, 0, 0, 1], [0.5, 1, 0, 1]), binge=(10, 8)), [])
    summary = ra.summarize([user, _user("active", turnover=2, rbo=None)])
    admin_schema.RecommenderDrift.model_validate(summary["drift"])
    latest = admin_schema.RecommenderLatest.model_validate(summary)
    assert latest.priors.classes and latest.priors.classes[0].own


def test_a_sloped_band_writes_its_prior_at_both_ends():
    """Entry age falls log-linearly from ×10 at one anime to ×2 at thirty; the finale's steps hold
    across each band."""
    assert ra._WRITTEN["entry_age", "≤ 3"] == pytest.approx([10, 6.656])
    assert ra._WRITTEN["entry_age", "4–8"] == pytest.approx([5.839, 4.135])
    assert ra._WRITTEN["entry_age", "> 30"] == [2]
    assert ra._WRITTEN["finale_sequel", "> 365"] == [0.7]


def test_drift_splits_quiet_from_active_users_and_counts_the_unknown():
    """Each group's median and worst; a user with nothing ranked on either side has no overlap."""
    drift = ra.summarize([
        _user("quiet", 1, 0.9), _user("quiet", 3, 0.5), _user("quiet", 2, None), _user("active", 5, 0.2),
        _user("unknown"),
    ])["drift"]
    assert drift["unknown"] == 1
    assert drift["quiet"]["users"] == 3 and drift["quiet"]["turnover"] == {"median": 2, "worst": 3}
    assert drift["quiet"]["rbo"] == {"median": pytest.approx(0.7), "worst": 0.5}
    assert drift["active"]["users"] == 1 and drift["active"]["turnover"] == {"median": 5, "worst": 5}
    assert ra.summarize([])["drift"]["quiet"] == {"users": 0, "turnover": None, "verdict_changes": None, "rbo": None}


HOT_ON = [(0.0, "all")]  # the settings' history: every hot anime admitted since before any pick


def _picks(*runs):
    """A ledger of natural picks, one event each, (anime, at) or (anime, at, kind), and a catalogue
    whose rows are the anime ids."""
    natural = [rc.Event(at, anime, 1.0, (), at, *kind) for anime, at, *kind in runs]
    led = SimpleNamespace(natural=natural, runs=[rc.Run(e.row, e.t, 1.0, i, i, e.kind) for i, e in enumerate(natural)])
    return led, SimpleNamespace(anime_id=np.arange(10))


def test_a_pick_is_the_rows_when_it_sat_on_a_row_since_the_event_before_it():
    """The log begins with its first stretch, at 50: anime 2, picked at 40, is no pick of its, and
    anime 1, picked at 60, sat on the row. Anime 3's two stretches both reach into its window
    (60, 100]: the better place counts, with its concept. Anime 4 was last seen before the event
    before it, anime 5 first shown after it was picked: neither was on a row it was picked from."""
    led, cat = _picks((2, 40), (1, 60), (3, 100), (4, 120), (5, 140))
    stretches = [ra.Stretch(*s) for s in [
        (1, 9, "genre", 50, 55), (3, 12, "mal", 50, 70), (3, 4, "watchlist", 80, 90),
        (4, 2, "finale", 50, 95), (5, 1, "genre", 150, 160),
    ]]
    assert ra.watch_through(led, cat, stretches, HOT_ON, []) == [(9, "genre"), (4, "watchlist"), None, None]
    assert ra.watch_through(led, cat, [], HOT_ON, []) == []


def test_a_paused_show_is_picked_when_it_was_started_and_its_resumption_is_no_pick():
    """Anime 1 rated on hold at 100 and on the row from 104: started before the row showed it.
    Anime 2 at 150, then anime 1 finished at 200, a resumption: no pick, though the row showed it
    then."""
    led, cat = _picks((1, 100), (2, 150), (1, 200, "finish"))
    stretches = [ra.Stretch(*s) for s in [(3, 5, "genre", 50, 60), (1, 1, "genre", 104, 300)]]
    assert ra.watch_through(led, cat, stretches, HOT_ON, []) == [None, None]


def test_a_rewatch_is_a_pick_only_when_the_row_could_have_offered_it(monkeypatch):
    """Anime 1 and 2 rewatched alone, both on the row: anime 1 listed then, anime 2 finished and
    unlisted, which no row offers."""
    monkeypatch.setattr(rc, "offerable", lambda cat, led, run: int(cat.anime_id[run.row]) == 1)
    led, cat = _picks((1, 100, "rewatch"), (2, 150, "rewatch"))
    stretches = [ra.Stretch(*s) for s in [(1, 3, "watchlist", 50, 120), (2, 4, "genre", 50, 160)]]
    assert ra.watch_through(led, cat, stretches, HOT_ON, []) == [(3, "watchlist")]


def test_a_hot_pick_the_row_could_not_show_is_no_pick():
    """Anime 1, 2 and 3 read hot from 0, anime 4 until 95; hot switched off at 90. Anime 1, picked at
    60 with hot on and not on the row, is the row's miss; anime 2, picked at 100 with hot off, could
    not be offered; anime 3, hot off too but on the row in its window, counts where it was; anime 4
    no longer read hot when picked at 130."""
    led, cat = _picks((1, 60), (2, 100), (3, 120), (4, 130))
    stretches = [ra.Stretch(3, 2, "genre", 50, 110)]
    hot = [(0.0, "all"), (90.0, "none")]
    tier = [ra.HotStretch(a, 0.0, math.inf) for a in (1, 2, 3)] + [ra.HotStretch(4, 0.0, 95.0)]
    assert ra.watch_through(led, cat, stretches, hot, tier) == [None, (2, "genre"), None]
    assert ra.watch_through(led, cat, stretches, hot, []) == [None, None, (2, "genre"), None]


def test_a_finale_level_holds_back_a_pick_by_its_stretchs_facts():
    """Picked on day 10 (and 20), off the row: its stretch's finale 3 days later, on the window's
    edge, is within Finale within 3 days, so the row could have offered it and it counts as the
    row's miss, while Finale within 1 day held it back, so it is no pick. One due next season is
    held back by every level but All, an undated finale by every finale level."""
    led, cat = _picks((1, 10 * rc.DAY), (2, 20 * rc.DAY))
    tier = [ra.HotStretch(1, 0.0, math.inf, ("airing",), 13.0), ra.HotStretch(2, 0.0, math.inf, ("airing", "soon"), 22.0)]
    picks = {level: ra.watch_through(led, cat, [ra.Stretch(9, 1, "genre", 0.0, math.inf)], [(0.0, level)], tier)
             for level in ("all", "airing", "finale_3_days", "finale_1_day")}
    assert picks == {"all": [None, None], "airing": [None], "finale_3_days": [None], "finale_1_day": []}
    undated = [ra.HotStretch(1, 0.0, math.inf, ("airing",))]
    assert ra.watch_through(led, cat, [ra.Stretch(9, 1, "genre", 0.0, math.inf)], [(0.0, "finale_7_days")], undated) == [None]


def test_picks_count_from_when_both_logs_exist():
    """The row's log from 50, the settings' history from 80: the pick at 60 has no setting to read."""
    led, cat = _picks((1, 60), (2, 100))
    stretches = [ra.Stretch(2, 1, "genre", 50, 100)]
    assert ra.watch_through(led, cat, stretches, [(80.0, "all")], []) == [(1, "genre")]


def test_watch_through_counts_the_picks_offered_by_place_and_family():
    users = [
        _user(picks=[(4, "watchlist"), (6, "genre"), None]), _user(picks=[(25, "finale"), (1, None)]), _user(),
    ]
    watch = ra.summarize(users)["watch_through"]
    assert (watch["users"], watch["picks"], watch["offered"]) == (2, 5, 4)
    assert watch["positions"] == {"1–5": 2, "6–10": 1, "11–25": 1}
    assert watch["families"] == {"list": 1, "timing": 1, "taste": 1, "length": 0, "quality": 0}
