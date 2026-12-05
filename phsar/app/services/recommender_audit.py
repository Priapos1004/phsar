"""The nightly refresh's audit of the recommender across users (docs/features/recommender.md,
"Serving"). Pure: the refresh hands it what it read and computed.

Its constants live here, not in `recommender_compute`, whose `version()` hashes every constant
there: one added to it would recompute every stored ranking."""

import math
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Callable, Sequence
from itertools import pairwise
from statistics import median
from typing import Any, NamedTuple

import numpy as np

from app.daos.recommendation_dao import ROW
from app.models.recommendation import RecommendationVerdict
from app.services import recommender_compute as rc

RBO_P = 0.9  # rank-biased overlap's persistence: the first ten places carry two thirds of the weight
ENTRY_AGE_BANDS = (1, 5, 30)  # anime since listed: each band's last
POSITIONS = (5, 10, ROW)  # the Home row's places a pick's best is counted in: each band's last

# The factors with a population prior, as the audit's classes: a class factor's own, a curve's bands
# of its grid, cut at each band's last value (the entry age's grid is log1p of the anime since).
_CLASSES: dict[str, tuple[str, ...]] = {
    "priority": ("unlisted", "high", "medium", "low"), "continuation": ("fresh start", "continuation"),
}
_FINALE = (tuple(d for d, _ in rc.FINALE_PRIOR[:-1]), rc.finale_days)
_BANDS: dict[str, tuple[tuple[int, ...], Callable[[np.ndarray], np.ndarray]]] = {
    "entry_age": (ENTRY_AGE_BANDS, np.expm1), "finale_fresh": _FINALE, "finale_sequel": _FINALE,
}


class Stretch(NamedTuple):
    """One stretch of the exposure log, its times in epoch seconds."""
    anime: int
    place: int  # its best
    concept: str | None
    opened: float
    seen: float  # last


Pick = tuple[int, str | None] | None  # the best place a pick held on the row and its concept, None when off it


class UserAudit(NamedTuple):
    """One user's night, summable across users: no figure here leaves the summary on its own."""
    group: str  # "quiet", "active" or "unknown": docs/features/recommender.md, "Serving"
    turnover: int  # anime new to the Home row
    verdict_changes: int  # among anime in both rankings
    rbo: float | None  # over the whole order; None when both are empty
    priors: dict[tuple[str, str], tuple[float, float, float, float]]  # (factor, class) → O, E, Σ E·prior, Σ E·table
    binge: tuple[int, int]  # the finishes that left a next part watchable, and those gone straight on from
    picks: list[Pick]  # `watch_through`


def home_row(ranking: Sequence[tuple[int, str, bool]]) -> list[int]:
    """The Home row of a ranking in order, as (anime id, verdict, hot): it must match the row
    `RecommendationDAO.expose` logs (`_recommended`)."""
    return [anime for anime, verdict, hot in ranking if verdict == RecommendationVerdict.RECOMMENDED and not hot][:ROW]


def rbo(a: Sequence[int], b: Sequence[int]) -> float | None:
    """Rank-biased overlap: the share of each prefix the two orders share, weighted by `RBO_P` per
    place, so 1 when alike, 0 when disjoint, and the top weighing most."""
    depth = max(len(a), len(b))
    if not depth:
        return None
    seen_a: set[int | None] = set()
    seen_b: set[int | None] = set()
    shared = total = 0.0
    for d in range(depth):
        # None past the shorter order's end, which only one of them can be at a time.
        x, y = (a[d] if d < len(a) else None), (b[d] if d < len(b) else None)
        shared += 1 if x == y else (x in seen_b) + (y in seen_a)
        seen_a.add(x)
        seen_b.add(y)
        total += RBO_P ** d * shared / (d + 1)
    return (1 - RBO_P) * total / (1 - RBO_P ** depth)


def _priors(evidence: dict[str, rc.Evidence]) -> dict[tuple[str, str], tuple[float, float, float, float]]:
    out: dict[tuple[str, str], tuple[float, float, float, float]] = {}
    for factor in (*_CLASSES, *_BANDS):
        if (e := evidence.get(factor)) is None:
            continue
        if factor in _CLASSES:
            labels, cls = _CLASSES[factor], np.arange(len(e.obs))
        else:
            assert e.at is not None, "a curve has its grid"
            edges, value = _BANDS[factor]
            labels = (f"≤ {edges[0]}", *(f"{lo + 1}–{hi}" for lo, hi in pairwise(edges)), f"> {edges[-1]}")
            cls = np.searchsorted(np.asarray(edges) + 0.5, value(e.at))  # whole days and anime
        for c, label in enumerate(labels):
            sel = cls == c
            out[factor, label] = (
                float(e.obs[sel].sum()), float(e.exp[sel].sum()),
                float((e.exp * e.prior)[sel].sum()), float((e.exp * e.table)[sel].sum()),
            )
    return out


def watch_through(led: rc.Ledger, cat: rc.Catalogue, stretches: Sequence[Stretch]) -> list[Pick]:
    """The user's natural picks, each a `Pick`: docs/features/recommender.md, "Serving"."""
    by_anime: defaultdict[int, list[Stretch]] = defaultdict(list)
    for s in stretches:
        by_anime[s.anime].append(s)
    start = min((s.opened for s in stretches), default=math.inf)
    picks: list[Pick] = []
    for run in led.runs:
        if run.t < start:
            continue
        since = float(led.t[led.t < run.t].max(initial=-math.inf))
        on = [s for s in by_anime.get(int(cat.anime_id[run.row]), ()) if s.opened <= run.t and s.seen >= since]
        best = min(on, key=lambda s: s.place, default=None)
        picks.append(None if best is None else (best.place, best.concept))
    return picks


def audit(
    group: str, before: Sequence[tuple[int, str, bool]], ranking: rc.Ranking, picks: list[Pick],
) -> UserAudit:
    """`before` the replaced ranking in order, as `home_row` reads one; `picks` `watch_through`'s."""
    after = [(t.anime_id, t.verdict, t.hot) for t in ranking.tiles]
    was = {anime: verdict for anime, verdict, _ in before}
    return UserAudit(
        group,
        len(set(home_row(after)) - set(home_row(before))),
        sum(anime in was and was[anime] != verdict for anime, verdict, _ in after),
        rbo([anime for anime, *_ in before], [anime for anime, *_ in after]),
        _priors(ranking.evidence),
        ranking.binge[:2],
        picks,
    )


def _spread(values: list[float], worst) -> dict[str, float] | None:
    return {"median": round(median(values), 3), "worst": round(worst(values), 3)} if values else None


def _ratio(a: float, b: float) -> float | None:
    return round(a / b, 3) if b else None


def summarize(audits: list[UserAudit]) -> dict[str, Any]:
    """The refresh summary's audit: docs/features/recommender.md, "Serving"."""
    drift: dict[str, Any] = {"unknown": sum(a.group == "unknown" for a in audits)}
    for g in ("quiet", "active"):
        group = [a for a in audits if a.group == g]
        drift[g] = {
            "users": len(group),
            "turnover": _spread([a.turnover for a in group], max),
            "verdict_changes": _spread([a.verdict_changes for a in group], max),
            "rbo": _spread([a.rbo for a in group if a.rbo is not None], min),
        }
    classes = []
    for key in dict.fromkeys(k for a in audits for k in a.priors):
        rows = [a.priors[key] for a in audits if key in a.priors]
        o, e, pe, te = np.sum(rows, axis=0).tolist()
        mine = [r for r in rows if r[1] > 0]  # the users with evidence in the class
        classes.append({
            "factor": key[0], "class": key[1], "picks": round(o, 3), "expected": round(e, 3),
            "observed": _ratio(o, e), "prior": _ratio(pe, e), "table": _ratio(te, e),
            "above": sum(uo > upe for uo, _, upe, _ in mine), "below": sum(uo < upe for uo, _, upe, _ in mine),
        })
    a_, b_ = rc.BINGE_PRIOR
    prior = a_ / (a_ + b_)
    n, k = sum(a.binge[0] for a in audits), sum(a.binge[1] for a in audits)
    went = [uk / un for un, uk in (a.binge for a in audits) if un]
    binge = {
        "finishes": n, "straight_on": k, "observed": _ratio(k, n), "prior": prior,
        "above": sum(r > prior for r in went), "below": sum(r < prior for r in went),
    }
    picks = [p for a in audits for p in a.picks]
    offered = [p for p in picks if p is not None]
    labels = [f"{lo + 1}–{hi}" for lo, hi in pairwise((0, *POSITIONS))]
    positions = dict.fromkeys(labels, 0)
    families = dict.fromkeys(rc.FAMILY.values(), 0)
    for place, concept in offered:
        positions[labels[bisect_left(POSITIONS, place)]] += 1
        if concept is not None:  # a tile no line lifts has no heading
            families[rc.FAMILY[concept]] += 1
    watch = {
        "users": sum(bool(a.picks) for a in audits), "picks": len(picks), "offered": len(offered),
        "share": _ratio(len(offered), len(picks)), "positions": positions, "families": families,
    }
    return {"drift": drift, "priors": {"classes": classes, "binge": binge}, "watch_through": watch}
