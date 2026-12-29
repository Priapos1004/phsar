"""The nightly refresh's audit of the recommender across users (docs/features/recommender.md,
"The audit"). Pure: the refresh hands it what it read and computed.

Its constants live here, not in `recommender_compute`, whose `version()` hashes every constant
there: one added to it would recompute every stored ranking."""

import math
from bisect import bisect_left, bisect_right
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
ENTRY_AGE_BANDS = (3, 8, 30)  # anime since listed: each band's last
POSITIONS = (5, 10, ROW)  # the Home row's places a pick's best is counted in: each band's last
PREDICTED = 1.0  # a user's own ratio in a class counts once their prior predicts this many picks there

# The factors with a population prior, as the audit's classes: a class factor's own, with its prior
# as written; a curve's bands of its grid, cut at each band's last value, with the grid's values in
# days or anime and the prior as written over those.
_CLASSES: dict[str, tuple[tuple[str, ...], tuple[float, ...]]] = {
    "priority": (("unlisted", "high", "medium", "low"), rc.PRIORITY_PRIOR),
    "continuation": (("fresh start", "continuation"), rc.CONTINUATION_PRIOR),
}
Curve = Callable[[np.ndarray], np.ndarray]
_FINALE: tuple[tuple[int, ...], Curve, Curve] = (
    tuple(int(d) for d, _ in rc.FINALE_PRIOR[:-1]), rc.finale_days, rc.finale_step,
)
_BANDS: dict[str, tuple[tuple[int, ...], Curve, Curve]] = {
    "entry_age": (ENTRY_AGE_BANDS, np.expm1, rc.entry_age_lift),
    "finale_fresh": _FINALE, "finale_sequel": _FINALE,
}


def _bands(edges: tuple[int, ...]) -> list[tuple[str, tuple[int, ...]]]:
    """A curve's bands, each its label and the values it starts and ends at: the last open-ended."""
    return [
        (f"≤ {edges[0]}", (0, edges[0])),
        *((f"{lo + 1}–{hi}", (lo + 1, hi)) for lo, hi in pairwise(edges)),
        (f"> {edges[-1]}", (edges[-1] + 1,)),
    ]


def _written() -> dict[tuple[str, str], list[float]]:
    """Each class's prior as `recommender_compute`'s constants write it: a curve band's at its first
    and last value, once where the two agree."""
    out = {(f, label): [lift] for f, (labels, lifts) in _CLASSES.items() for label, lift in zip(labels, lifts, strict=True)}
    for f, (edges, _, written) in _BANDS.items():
        for label, span in _bands(edges):
            out[f, label] = list(dict.fromkeys(round(float(written(np.asarray(v))), 3) for v in span))
    return out


_WRITTEN = _written()


class Stretch(NamedTuple):
    """One stretch of the exposure log, its times in epoch seconds."""
    anime: int
    place: int  # its best
    concept: str | None
    opened: float
    seen: float  # last


class HotStretch(NamedTuple):
    """One stretch of the hot log, its times in epoch seconds."""
    anime: int
    opened: float
    closed: float  # inf while open
    reasons: tuple[str, ...] = ()  # `recommender_compute.HOT_REASONS`; none on a stretch the levels predate
    finale: float = math.inf  # its airing blockers' latest finale, a day; inf when none was stored


Pick = tuple[int, str | None] | None  # the best place a pick held on the row and its concept, None when off it


class UserAudit(NamedTuple):
    """One user's night, summable across users: no figure here leaves the summary on its own."""
    group: str  # "quiet", "active" or "unknown": docs/features/recommender.md, "The audit"
    turnover: int  # anime new to the Home row
    verdict_changes: int  # among anime in both rankings
    rbo: float | None  # over the whole order; None when both are empty
    priors: dict[tuple[str, str], tuple[float, float, float]]  # (factor, class) → O, E, Σ E·prior
    binge: tuple[int, int]  # the natural events that left a next part watchable, and those gone straight on from
    picks: list[Pick]  # `watch_through`


def home_row(ranking: Sequence[tuple[int, str, bool]]) -> list[int]:
    """The Home row of a ranking in order, as (anime id, verdict, held): it must match the row
    `RecommendationDAO.expose` logs (`_recommended`)."""
    return [anime for anime, verdict, held in ranking if verdict == RecommendationVerdict.RECOMMENDED and not held][:ROW]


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


def _priors(evidence: dict[str, rc.Evidence]) -> dict[tuple[str, str], tuple[float, float, float]]:
    out: dict[tuple[str, str], tuple[float, float, float]] = {}
    for factor in (*_CLASSES, *_BANDS):
        if (e := evidence.get(factor)) is None:
            continue
        if factor in _CLASSES:
            labels, cls = _CLASSES[factor][0], np.arange(len(e.obs))
        else:
            assert e.at is not None, "a curve has its grid"
            edges, value, _ = _BANDS[factor]
            labels, cls = tuple(label for label, _ in _bands(edges)), np.searchsorted(np.asarray(edges) + 0.5, value(e.at))  # whole days and anime
        for c, label in enumerate(labels):
            sel = cls == c
            out[factor, label] = float(e.obs[sel].sum()), float(e.exp[sel].sum()), float((e.exp * e.prior)[sel].sum())
    return out


def watch_through(
    led: rc.Ledger, cat: rc.Catalogue, stretches: Sequence[Stretch], hot_setting: Sequence[tuple[float, str]],
    hot_log: Sequence[HotStretch],
) -> list[Pick]:
    """The user's natural picks, each a `Pick`: docs/features/recommender.md, "The audit".
    `hot_setting` is the user's hot level over time, `(since, level)` in order."""
    by_anime: defaultdict[int, list[Stretch]] = defaultdict(list)
    for s in stretches:
        by_anime[s.anime].append(s)
    read_hot: defaultdict[int, list[HotStretch]] = defaultdict(list)
    for h in hot_log:
        read_hot[h.anime].append(h)
    since_hot = [t for t, _ in hot_setting]
    start = max(min((s.opened for s in stretches), default=math.inf), since_hot[0] if hot_setting else math.inf)
    picks: list[Pick] = []
    for run in led.runs:
        if run.t < start or run.kind == "finish" or (run.kind == "rewatch" and not rc.offerable(cat, led, run)):
            continue
        since = max((e.end for e in led.natural[:run.first]), default=-math.inf)
        anime = int(cat.anime_id[run.row])
        on = [s for s in by_anime.get(anime, ()) if s.opened <= run.t and s.seen >= since]
        best = min(on, key=lambda s: s.place, default=None)
        level = hot_setting[bisect_right(since_hot, run.t) - 1][1]
        if best is None and any(
            h.opened <= run.t < h.closed and not rc.admits(level, h.reasons, h.finale, run.t) for h in read_hot.get(anime, ())
        ):
            continue  # hot where the user's level held it back: no row could have offered it
        picks.append(None if best is None else (best.place, best.concept))
    return picks


def audit(
    group: str, before: Sequence[tuple[int, str, bool]], ranking: rc.Ranking, picks: list[Pick],
) -> UserAudit:
    """`before` the replaced ranking in order, as `home_row` reads one; `picks` `watch_through`'s."""
    after = [(t.anime_id, t.verdict, t.held) for t in ranking.tiles]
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


def _stats(values: list[float], **of: Callable[[list[float]], float]) -> dict[str, float] | None:
    return {name: round(f(values), 3) for name, f in of.items()} if values else None


def _ratio(a: float, b: float) -> float | None:
    return round(a / b, 3) if b else None


def _check(users: Sequence[tuple[float, float, float]]) -> dict[str, Any]:
    """A prior's evidence over the users whose own (picks, expected, expected under their prior) has
    a count behind it, their prior predicting `PREDICTED` picks or more: their picks over expected
    pooled, and the range of each one's own."""
    counted = [(uo, ue) for uo, ue, up in users if up >= PREDICTED]
    o, e = sum(uo for uo, _ in counted), sum(ue for _, ue in counted)
    own = [uo / ue for uo, ue in counted]
    return {"pooled": _ratio(o, e), "own": _stats(own, min=min, max=max), "users": len(counted)}


def summarize(audits: list[UserAudit]) -> dict[str, Any]:
    """The refresh summary's audit: docs/features/recommender.md, "The audit"."""
    drift: dict[str, Any] = {"unknown": sum(a.group == "unknown" for a in audits)}
    for g in ("quiet", "active"):
        group = [a for a in audits if a.group == g]
        drift[g] = {
            "users": len(group),
            "turnover": _stats([a.turnover for a in group], median=median, worst=max),
            "verdict_changes": _stats([a.verdict_changes for a in group], median=median, worst=max),
            "rbo": _stats([a.rbo for a in group if a.rbo is not None], median=median, worst=min),
        }
    classes = []
    for key in dict.fromkeys(k for a in audits for k in a.priors):
        rows = [a.priors[key] for a in audits if key in a.priors]
        _, e, pe = np.sum(rows, axis=0).tolist()
        classes.append({"factor": key[0], "label": key[1], "prior": _ratio(pe, e), "written": _WRITTEN[key], **_check(rows)})
    a_, b_ = rc.BINGE_PRIOR
    prior = a_ / (a_ + b_)
    binge = {"prior": round(prior, 3), **_check([(uk, un, un * prior) for un, uk in (a.binge for a in audits)])}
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
        "positions": positions, "families": families,
    }
    return {"drift": drift, "priors": {"classes": classes, "binge": binge}, "watch_through": watch}
