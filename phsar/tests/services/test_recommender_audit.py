"""`recommender_audit` on hand-built rankings and evidence: what the nightly refresh reports across
users."""

import numpy as np
import pytest

from app.daos.recommendation_dao import ROW
from app.services import recommender_audit as ra
from app.services import recommender_compute as rc


def _tile(anime, verdict="recommended", hot=False):
    return rc.Tile(anime, 0, verdict, hot, None, ())


def _ranking(tiles=(), evidence=None, binge=(0, 0)):
    return rc.Ranking(list(tiles), None, evidence or {}, (*binge, 0.6))  # type: ignore[arg-type]  # no past kept


def _user(group="quiet", turnover=0, rbo=1.0, priors=None, binge=(0, 0)):
    return ra.UserAudit(group, turnover, 0, rbo, priors or {}, binge)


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
    after = [_tile(1, hot=True), _tile(2, "ranked"), *(_tile(a) for a in range(3, ROW + 2)), _tile(ROW + 5)]
    audit = ra.audit("active", before, _ranking(after))
    assert (audit.group, audit.turnover, audit.verdict_changes) == ("active", 2, 1)


def _finale(obs, exp, centring=1.2):
    """A fresh finale curve with one grid point per band: 30 and 31 days either side of the first edge."""
    table = np.array([4.0, 2.0, 1.0, 0.7])
    at = np.log(np.array([30.0, 31.0, 200.0, 1000.0]) + 8)
    return {"finale_fresh": rc.Evidence(np.array(obs, dtype=float), np.array(exp, dtype=float), table * centring, table, at)}


def test_the_priors_pool_every_users_picks_and_count_who_sits_above_their_prior():
    """Each band sums the users' picks and expected picks; the prior is the centred one they shrink
    toward, the table the prior as written, both weighted by the evidence. A user sits above when
    their picks pass their own prior's expectation; a band without evidence reads none."""
    users = [
        ra.audit("quiet", [], _ranking(evidence=_finale([6, 0, 0, 1], [1, 1, 0, 1]), binge=(10, 8))),
        ra.audit("quiet", [], _ranking(evidence=_finale([0, 1, 0, 0], [1, 0, 0, 1]), binge=(5, 1))),
        ra.audit("unknown", [], _ranking(binge=(0, 0))),
    ]
    priors = ra.summarize(users)["priors"]
    bands = {c["class"]: c for c in priors["classes"]}
    assert list(bands) == ["≤ 30", "31–90", "91–365", "> 365"]
    assert bands["≤ 30"] == {
        "factor": "finale_fresh", "class": "≤ 30", "picks": 6, "expected": 2, "observed": 3,
        "prior": 4.8, "table": 4, "above": 1, "below": 1,
    }
    assert (bands["91–365"]["observed"], bands["91–365"]["above"], bands["91–365"]["below"]) == (None, 0, 0)
    assert priors["binge"] == {"finishes": 15, "straight_on": 9, "observed": 0.6, "prior": 0.6, "above": 1, "below": 1}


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
