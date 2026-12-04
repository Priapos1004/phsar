"""The recommender's numerics: a user's natural history, the candidates and what picking one
commits to, and the rankings over them. The pooled conditional logit scores features into the
per-user calibrated row (the slate), each pick with its reason, as docs/features/recommender.md
describes. The observed-over-expected model (`rank`) reads per-user estimates instead; its
section below says how.

Like `galaxy_compute`, whose `distances` it compares stars with, it imports nothing else
from the app: the rows arrive with the app's own definitions resolved
(`recommender_service.load_inputs`), so it can run in a spawned child and replay any past
moment.

The logit's tuned constants were measured on the prod data:
compound-docs/2026-11-12-v0.16.6-recommender.md.
"""

import hashlib
import math
from bisect import bisect_left
from collections import defaultdict
from datetime import date, timedelta
from functools import cache, partial
from typing import Any, NamedTuple

import numpy as np

from app.services.galaxy_compute import distances

# --- What counts as the user's own order --------------------------------------------------
# The implausible-day and import thresholds: docs/features/recommender.md, "The natural history".
IMPORT_MIN_ANIME = 5
WATCH_HOURS_PER_DAY = 16
IMPORT_GAP_DAYS = 14

# --- What picking an anime commits to ------------------------------------------------------
# The readiness rule's standalone line: docs/features/readiness.md, "The standalone rule".
STANDALONE_SECONDS = 20 * 3600
LENGTH_EDGES = (5, 15, 40)  # hours: the length buckets' edges
# A media's hours when MAL leaves a count out: the catalogue's median for its type.
MEDIAN_EPISODES = {"TV": 13, "ONA": 12, "Movie": 1, "Special": 1, "OVA": 1, "TVSpecial": 1}
MEDIAN_DURATION = {"TV": 1420, "Movie": 5160, "ONA": 641, "Special": 660, "OVA": 1500, "TVSpecial": 1441}
# Days from a commitment's finale to now that bound its freshness buckets (`finale_bucket`).
FINALE_EDGES = (-7, 30, 90, 365, 730)
# Days ago that bound the older release-age buckets (`age_bucket`): two, five and ten years.
ERA_DAYS = (730, 1826, 3652)

# --- Features -------------------------------------------------------------------------------
LAGS = 3  # the last picks matched one by one
RECENT = 10  # the picks the decayed similarity reads
RECENT_HALF_LIFE = 3  # in picks
KNN = 20
FAVOURITE = 0.8  # own-percentile at or above which a rated anime is a favourite (top 20%)
PROPENSITY_HALF_LIFE = 10  # in picks, for the release-age, finale and length propensities
PROPENSITY_PRIOR = 2  # pseudo-picks pulling a propensity toward availability
DUE_PRIOR = 2  # pseudo-gaps pulling a facet's mean gap toward the facet's pooled gap
TREND_RECENT, TREND_BEFORE = 5, 10
LONG_HOURS = 10
# The intensity moderators' spread over the bake-off's decisions: the interactions are not
# standardised per decision, since the moderator is the same for every candidate.
LOAD_MEAN, LOAD_SD = -0.1291, 0.8036
LONG_MEAN, LONG_SD = 3.7243, 0.9476

# --- The row --------------------------------------------------------------------------------
ROW = 25  # the Home row's length, and the window the caps and slots apply to
# What `recommended` keeps and the row's see-all lists: past it the ranking is only its tail,
# and most of the catalogue is a candidate, so "every ranked anime" would barely filter.
RECOMMENDED = 250
EXPLORE_SLOTS = (8, 16, 24)  # 1-based positions in each window of ROW
REGION_CAP = 3  # tiles per galaxy region in each window
EXPLORE_COVERAGE = 1 / 3  # regions in the user's least-covered third feed the explore slots
CAP_PRIOR = 20  # pseudo-picks pulling a user's pick mix toward the pooled one
POOLED_LISTED = 0.68  # share of natural picks that were listed (the prod dumps' reconstruction)
POOLED_CONTINUATION = 0.23  # share of natural picks that continued a started anime
ALPHA = 0.5  # the enjoyment tilt: score + ALPHA · z(kNN own-percentile)

NAMES: tuple[str, ...] = (
    "F1_sim_lag1", "F1_sim_lag2", "F1_sim_lag3", "F1_sim_decay10",
    *(f"F2_{facet}_lag{k}" for k in range(1, LAGS + 1)
      for facet in ("sector", "region", "genreJac", "studio", "len", "age")),
    "F3_due_sector_ev", "F3_due_sector_days", "F3_never_sector",
    "F3_due_region_ev", "F3_due_region_days", "F3_never_region",
    "F3_due_len_ev", "F3_due_len_days", "F3_never_len",
    "F3_due_age_ev", "F3_due_age_days", "F3_never_age",
    "F3_never_genre", "F3_due_genre_ev", "F3_due_genre_days",
    "F4_trend_sector", "F4_trend_len", "F4_trend_genre",
    "F5_knn_pct", "F5_top20_sim", "F5_mal", "F5_mal_missing", "F5_logvotes",
    "F6_loglen", "F6_long",
    "F7_is_cont", "F7_own_pct", "F7_log_days_since",
    "F8_age_propensity",
    "F6_loglen_x_load", "F6_long_x_days",
    "F9_len_propensity", "W_p1", "W_p2", "W_p3", "W_log_age", "W_backlog",
    "F10_finale_propensity",
)
COLUMN = {name: i for i, name in enumerate(NAMES)}


def family(name: str) -> str:
    return "F6x" if "_x_" in name else name.split("_")[0]


HARNESS = ("F3", "F4", "F6x")  # what `decide(harness=True)` adds: never ranked
# The intensity interactions are already scaled; which features stay raw and why:
# docs/features/recommender.md, "The ranking".
SCALED = np.array([family(name) not in ("F6x", "W") for name in NAMES])

# What a feature says about a pick, when its group contributes the most to its score. A group
# absent from this map never leads a reason.
REASON_OF = {
    "F1": "recent", "F2": "recent", "F5_top20_sim": "favourite", "F5_mal": "popular",
    "F5_mal_missing": "popular", "F5_logvotes": "popular",
    "F8": "fresh", "F10": "fresh", "W": "watchlist",
}
_REASON_COLUMNS: dict[str, list[int]] = defaultdict(list)
for _name, _j in COLUMN.items():
    _kind = REASON_OF.get(_name) or REASON_OF.get(_name.split("_")[0])
    if _kind:
        _REASON_COLUMNS[_kind].append(_j)

# Its keys are what ranks. Where the weights come from and why the rest stay out:
# docs/features/recommender.md, "The ranking"; the compound doc has their numbers.
WEIGHTS: dict[str, float] = {
    "F1_sim_decay10": 0.33, "F2_sector_lag1": -0.11, "F2_region_lag1": 0.06, "F2_genreJac_lag1": 0.17,
    "F2_studio_lag1": 0.13, "F2_len_lag1": 0.01, "F2_age_lag1": 0.1, "F5_knn_pct": -0.24,
    "F5_top20_sim": 0.65, "F5_mal": -0.09, "F5_mal_missing": -0.14, "F5_logvotes": 0.45,
    "F6_loglen": -0.13, "F6_long": -0.24, "F7_is_cont": 0.06, "F8_age_propensity": 0.23,
    "F9_len_propensity": 0.22, "W_p1": 0.57, "W_p2": 0.11, "W_p3": -0.31, "W_log_age": 0.08,
    "W_backlog": 0.77, "F10_finale_propensity": 0.43,
}

VERSION = 2
EPOCH = date(1970, 1, 1)
DAY = 86400.0


def version() -> str:
    """What a ranking is computed with: `VERSION` and every module constant, the weights
    included."""
    constants = sorted((k, repr(v)) for k, v in globals().items() if k.isupper())
    return f"{VERSION}-{hashlib.sha256(repr(constants).encode()).hexdigest()[:12]}"


# --- Rows in ----------------------------------------------------------------------------------

class MediaRow(NamedTuple):
    media_id: int
    anime_id: int
    mal_id: int
    main: bool  # in `MAIN_STORY_RELATIONS`
    media_type: str
    episodes: int | None
    duration_seconds: int | None
    total_watch_time: int | None  # `Media.total_watch_time`
    season_year: int | None
    season_name: str | None
    season_key: int | None  # `search_filters.SEASON_KEY`
    aired_from: date | None
    aired_to: date | None
    unaired: bool  # airing_status is "Not yet aired"
    airing: bool  # airing_status is "Currently Airing"


class StarRow(NamedTuple):
    anime_id: int
    features: list[float]
    uncertainty: float
    sector: int
    region: int
    score: float | None  # the anime's MAL score and votes, as the app shows them
    votes: float | None
    genres: tuple[str, ...]  # its majority genres and themes
    studios: tuple[str, ...]  # behind its main story
    top_percent: float | None = None  # the "Top N%" badge, None when unscored


class RatingRow(NamedTuple):
    media_id: int
    rating: float
    status: str  # a `WatchStatus` value
    created_at: float  # epoch seconds
    watched_at: float | None  # the first watch event, epoch seconds
    episodes_watched: int | None


class ListingRow(NamedTuple):
    """One stretch of a watchlist entry at one priority. A live entry runs from its last
    change to now (`until` None); history rebuilt from the dumps splits an entry at each
    change and ends it where it left the list."""
    media_id: int
    priority: int
    since: float  # listed, or last changed
    until: float | None
    tag: str | None = None  # the list's name


def listings_from_log(events: list[tuple[int, str, int, str | None, float]]) -> list[ListingRow]:
    """Each entry's stretches from the watchlist's log, `(media_id, kind, priority, tag, at)` in
    order: an add or a change opens one, closing the one before, and a removal closes it."""
    current: dict[int, tuple[int, float, str | None]] = {}
    out = []
    for media_id, kind, priority, tag, at in events:
        if media_id in current:
            prio, since, list_ = current.pop(media_id)
            out.append(ListingRow(media_id, prio, since, at, list_))
        if kind != "removed":
            current[media_id] = (priority, at, tag)
    out.extend(ListingRow(m, prio, since, None, list_) for m, (prio, since, list_) in current.items())
    return out


class Pick(NamedTuple):
    anime_id: int
    rank: int
    kind: str
    ref_anime_id: int | None
    detail: str | None


# --- Time ---------------------------------------------------------------------------------------

def _day(t: float) -> int:
    return math.floor(t / DAY)


def _quarter_start(day: int) -> int:
    d = EPOCH + timedelta(days=day)
    return (date(d.year, 3 * ((d.month - 1) // 3) + 1, 1) - EPOCH).days


def _start_day(m: MediaRow) -> float:
    """The day a media's season starts, else the day it aired, else NaN."""
    if m.season_key:
        year, rank = divmod(m.season_key, 10)
        return float((date(year, 3 * rank - 2, 1) - EPOCH).days)
    return float((m.aired_from - EPOCH).days) if m.aired_from else math.nan


def _finale_day(m: MediaRow) -> float:
    """The day a media's last episode airs: its end date, else for an airing season a week
    per episode after its start (inf when even that is unknown), else the day it aired."""
    if m.aired_to:
        return float((m.aired_to - EPOCH).days)
    if m.airing:
        if m.aired_from and m.episodes:
            return float((m.aired_from - EPOCH).days + 7 * (m.episodes - 1))
        return math.inf
    return float((m.aired_from - EPOCH).days) if m.aired_from else math.nan


def age_bucket(start: np.ndarray, t: float) -> np.ndarray:
    """How long before `t` a season started: 0 this season (a future start included), 1 last
    season, then up to 2, 5 and 10 years, 5 older, 6 unknown. Seasons are calendar quarters."""
    today = _day(t)
    this = _quarter_start(today)
    last = _quarter_start(this - 1)
    age = today - start
    with np.errstate(invalid="ignore"):
        return np.select(
            [np.isnan(start), start >= this, start >= last, *(age <= edge for edge in ERA_DAYS)],
            [6, 0, 1, 2, 3, 4], default=5,
        ).astype(np.int64)


def length_bucket(hours: np.ndarray) -> np.ndarray:
    return np.digitize(hours, LENGTH_EDGES).astype(np.int64)


def finale_bucket(finale: np.ndarray, t: float) -> np.ndarray:
    """How fresh a commitment is by its finale (`FINALE_EDGES`): 0 airing with the finale
    over a week ahead, 1 finale week to a month after, … 5 older, 6 unknown."""
    since = _day(t) - finale
    bucket = np.digitize(since, FINALE_EDGES, right=True).astype(np.int64)
    return np.where(np.isnan(since), len(FINALE_EDGES) + 1, bucket)


# --- The catalogue -------------------------------------------------------------------------------

class Catalogue(NamedTuple):
    """Every star with the facts the features read, and every media of a starred anime in
    (anime, chronological) order. Built once per recompute from the DAO's rows."""
    anime_id: np.ndarray
    row_of: dict[int, int]
    features: np.ndarray
    uncertainty: np.ndarray
    sector: np.ndarray
    region: np.ndarray
    mal: np.ndarray
    mal_missing: np.ndarray
    votes: np.ndarray  # log1p
    genres: np.ndarray  # (anime, genre) bool
    studios: np.ndarray  # (anime, studio) bool
    position_of: dict[int, int]
    media_row: np.ndarray
    main: np.ndarray
    hours: np.ndarray  # imputed where MAL leaves a count out
    raw_episodes: np.ndarray  # NaN when unknown
    raw_duration: np.ndarray
    standalone: np.ndarray
    start: np.ndarray  # day, NaN when unknown
    finale: np.ndarray  # day its last episode airs, inf while airing with no end in sight
    finale_dated: np.ndarray  # the finale is MAL's end date or a single episode's day, not estimated
    aired_day: np.ndarray  # NaN when no air date
    unaired: np.ndarray
    ready: list["ReadyItem"]  # each media's readiness facts, its watch status left to the user
    main_of: list[list[int]]  # per star, its main-story media positions
    genre_names: list[str]  # the `genres` columns
    top_percent: np.ndarray  # per star, NaN when unscored
    mal_band: np.ndarray  # (star, band) soft membership in `MAL_BANDS`' bands, the last one unscored
    gem: np.ndarray  # per star: the Hidden gems carousel's rule holds
    sector_ix: np.ndarray  # per star, its sector and region as 0-based indices
    region_ix: np.ndarray
    story_hours: np.ndarray  # per star, its aired main story's hours and earliest start, as an
    story_start: np.ndarray  # import's anime is weighed when its whole story was the commitment
    first_aired: np.ndarray  # per star, the day its main story first aired


def catalogue(
    stars: list[StarRow], media: list[MediaRow], chronological, hidden_gem: dict[str, float] | None = None,
) -> Catalogue:
    """`chronological(season_year, season_name, mal_id)` is the project's media order
    (`filter_service.chronological_media_key`) and `hidden_gem` the Hidden gems carousel's
    params, both passed in so this module stays app-free; without the rule no anime is a gem."""
    row_of = {s.anime_id: i for i, s in enumerate(stars)}
    media = sorted(
        (m for m in media if m.anime_id in row_of),
        key=lambda m: (row_of[m.anime_id], chronological(m.season_year, m.season_name, m.mal_id)),
    )
    n = len(stars)
    rows = np.array([row_of[m.anime_id] for m in media], dtype=np.int64)
    main = np.array([m.main for m in media], dtype=bool)
    hours = np.array([
        (m.episodes or MEDIAN_EPISODES.get(m.media_type, 1))
        * (m.duration_seconds or MEDIAN_DURATION.get(m.media_type, 1)) / 3600
        for m in media
    ])
    genre_col = {g: i for i, g in enumerate(sorted({g for s in stars for g in s.genres}))}
    studio_col = {s: i for i, s in enumerate(sorted({x for s in stars for x in s.studios}))}
    genres = np.zeros((n, len(genre_col)), dtype=bool)
    studios = np.zeros((n, len(studio_col)), dtype=bool)
    for r, s in enumerate(stars):
        genres[r, [genre_col[g] for g in s.genres]] = True
        studios[r, [studio_col[x] for x in s.studios]] = True
    mal = np.array([math.nan if s.score is None else s.score for s in stars], dtype=float)
    mal_missing = np.isnan(mal)
    mal[mal_missing] = np.nanmean(mal) if (~mal_missing).any() else 0.0
    main_of: list[list[int]] = [[] for _ in range(n)]
    for p in np.flatnonzero(main).tolist():
        main_of[rows[p]].append(p)
    top = np.array([s.top_percent for s in stars], dtype=float)
    band = np.zeros((n, len(MAL_BANDS) + 2))
    band[~np.isnan(top), :-1] = _soft_classes(top[~np.isnan(top)], MAL_BANDS, MAL_SOFT)
    band[np.isnan(top), -1] = 1
    votes = np.array([s.votes or 0.0 for s in stars], dtype=float)
    gem = np.zeros(n, dtype=bool)
    if hidden_gem:
        gem = (~mal_missing & (mal >= hidden_gem["score_min"])
               & (votes >= hidden_gem["scored_by_min"]) & (votes <= hidden_gem["scored_by_max"]))
    aired_day = np.array([float((m.aired_from - EPOCH).days) if m.aired_from else math.nan for m in media])
    unaired = np.array([m.unaired for m in media], dtype=bool)
    first_aired = np.full(n, np.inf)
    np.minimum.at(first_aired, rows[main], np.where(np.isnan(aired_day), np.where(unaired, np.inf, -np.inf), aired_day)[main])
    sector = np.array([s.sector for s in stars], dtype=np.int64)
    region = np.array([s.region for s in stars], dtype=np.int64)
    cat = Catalogue(
        anime_id=np.array([s.anime_id for s in stars], dtype=np.int64), row_of=row_of,
        features=np.array([s.features for s in stars], dtype=np.float64) if n else np.zeros((0, 0)),
        uncertainty=np.array([s.uncertainty for s in stars], dtype=np.float64),
        sector=sector, region=region,
        mal=mal, mal_missing=mal_missing.astype(float),
        votes=np.log1p(votes),
        genres=genres, studios=studios,
        position_of={m.media_id: i for i, m in enumerate(media)},
        media_row=rows, main=main, hours=hours,
        raw_episodes=np.array([m.episodes or math.nan for m in media], dtype=float),
        raw_duration=np.array([m.duration_seconds or math.nan for m in media], dtype=float),
        standalone=np.array([(m.total_watch_time or 0) >= STANDALONE_SECONDS for m in media], dtype=bool),
        start=np.array([_start_day(m) for m in media]),
        finale=np.array([_finale_day(m) for m in media]),
        finale_dated=np.array([bool(m.aired_to or (m.episodes == 1 and m.aired_from)) for m in media], dtype=bool),
        aired_day=aired_day, unaired=unaired,
        ready=[
            ReadyItem(m.main, "airing" if m.airing else "unaired" if m.unaired else "aired",
                      m.season_key, None, m.total_watch_time)
            for m in media
        ],
        main_of=main_of, genre_names=list(genre_col),
        top_percent=top, mal_band=band, gem=gem,
        sector_ix=np.unique(sector, return_inverse=True)[1], region_ix=np.unique(region, return_inverse=True)[1],
        story_hours=np.zeros(n), story_start=np.zeros(n), first_aired=first_aired,
    )
    hours_, start_, _, _ = _commitment(cat, cat.main & ~cat.unaired, n)
    return cat._replace(story_hours=np.maximum(hours_, MIN_HOURS), story_start=start_)


# --- A user's history --------------------------------------------------------------------------

class Event(NamedTuple):
    """A natural anime event: one anime's media first watched on one day."""
    t: float
    row: int
    hours: float
    media: tuple[int, ...]  # catalogue positions
    end: float  # when its last media finished


class Run(NamedTuple):
    """Consecutive natural events of one anime, whatever the days between: one pick, its
    watch time summed. The pick clock ticks per run, and every decision starts one."""
    row: int
    t: float
    hours: float
    first: int  # its first and last event in `Ledger.natural`
    last: int


class Ledger(NamedTuple):
    """One user's history, prepared once: every rated media with its event time, the
    natural events in order, each natural pick's own state, the watchlist's stretches and
    the franchise signals the readiness verdict reads."""
    position: np.ndarray  # catalogue position of each rated media
    t: np.ndarray  # its event time
    rating: np.ndarray
    status: np.ndarray  # each rated media's `WatchStatus` value
    natural: list[Event]
    runs: list[Run]
    start: int | None  # the first natural day
    pick_length: np.ndarray  # each natural pick's length, release-age and finale bucket at its
    pick_age: np.ndarray  # time, and whether it continued a started anime
    pick_finale: np.ndarray
    pick_cont: np.ndarray
    listed: list[tuple[int, int, float, float, str | None]]  # (position, priority, since, until, tag)
    pick_listed: np.ndarray  # whether each natural pick was listed at the time, NaN when unknown
    listed_from: float  # when `listed` starts to hold the whole history, inf when it never does
    franchise: dict[int, tuple[bool, int | None]]  # per star: `franchise_signals`


def event_time(r: RatingRow) -> float:
    """When the user finished a media: its first watch event when completed (an
    on_hold → completed edit counts when it was finished), else when it was rated."""
    return r.watched_at if r.status == "completed" and r.watched_at is not None else r.created_at


def natural_days(days: dict[int, tuple[float, int]], override: int | None) -> tuple[set[int], int | None]:
    """Which of the rating days (day → (hours, distinct anime)) are natural, and the first
    natural day. docs/features/recommender.md, "The natural history", gives the rule."""
    order = sorted(days)
    implausible: list[int] = []
    previous = None
    for d in order:
        hours, anime = days[d]
        gap = 1 if previous is None else d - previous
        if anime >= IMPORT_MIN_ANIME and hours > WATCH_HOURS_PER_DAY * gap:
            implausible.append(d)
        previous = d
    if override is not None:
        start = override
    else:
        start = None
        if implausible and implausible[0] - order[0] < IMPORT_GAP_DAYS:
            end = implausible[0]
            for d in implausible[1:]:
                if d - end >= IMPORT_GAP_DAYS:
                    break
                end = d
            start = end + 1
    first = order[0] if start is None and order else start
    skip = set(implausible)
    return {d for d in order if d >= first and d not in skip} if first is not None else set(), first


def watch_hours(watched: np.ndarray, episodes: np.ndarray, duration: np.ndarray) -> np.ndarray:
    """The hours each rating stands for: the episodes watched, else the media's, times its
    episode length. NaN marks unknown, which counts as none."""
    return np.nan_to_num(np.where(np.isnan(watched), episodes, watched)) * np.nan_to_num(duration) / 3600


def natural_ratings(
    t: np.ndarray, hours: np.ndarray, anime: list[int], override: float | None,
) -> tuple[np.ndarray, int | None]:
    """Which ratings are in the user's own order, and its first day: `natural_days` over each
    day's watch time and distinct anime. `override` is the event time of the rating the user
    chose to start at; docs/features/recommender.md, "The natural history", gives the rule."""
    ordered = t >= (-math.inf if override is None else override)
    day_of = np.floor(t / DAY).astype(np.int64)
    days: dict[int, list] = defaultdict(lambda: [0.0, set()])
    for i in np.flatnonzero(ordered).tolist():
        days[int(day_of[i])][0] += hours[i]
        days[int(day_of[i])][1].add(anime[i])
    natural, start = natural_days(
        {d: (h, len(a)) for d, (h, a) in days.items()},
        math.floor(override / DAY) if override is not None else None,
    )
    return ordered & np.isin(day_of, list(natural)), start


def ledger(
    cat: Catalogue, ratings: list[RatingRow], listings: list[ListingRow],
    override: float | None = None, franchise: dict[int, tuple[bool, int | None]] | None = None,
    listed_from: float = math.inf,
) -> Ledger:
    """`override` is the chosen start's event time (`natural_ratings`). `franchise` maps anime
    ids to `franchise_signals`; a past moment reads them as they stand today. `listed_from` is
    when `listings` start to hold the whole watchlist history: a pick before it, or with no
    such history, has an unknown listing."""
    rated = [r for r in ratings if r.media_id in cat.position_of]
    position = np.array([cat.position_of[r.media_id] for r in rated], dtype=np.int64)
    t = np.array([event_time(r) for r in rated], dtype=float)
    watched = np.array([np.nan if r.episodes_watched is None else r.episodes_watched for r in rated], dtype=float)
    hours = watch_hours(watched, cat.raw_episodes[position], cat.raw_duration[position])
    day_of = np.floor(t / DAY).astype(np.int64).tolist()
    row_of = cat.media_row[position].tolist()
    keep, start = natural_ratings(t, hours, row_of, override)
    grouped: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i in np.flatnonzero(keep).tolist():
        grouped[(row_of[i], day_of[i])].append(i)
    ratings_ = np.array([r.rating for r in rated], dtype=float)
    events = sorted(
        Event(t=float(t[ix].min()), row=row, hours=float(hours[ix].sum()), media=tuple(position[ix].tolist()),
              end=float(t[ix].max()))
        for (row, _), ix in grouped.items()
    )
    status = np.array([r.status for r in rated], dtype="U9")
    lengths, ages, finales, conts = [], [], [], []
    for e in events:
        before = t < e.t
        s = state(cat, e.t, position[before], status[before])
        if s.candidate[e.row]:
            span = (s.hours[e.row], s.start[e.row], s.finale[e.row])
        else:
            own = list(e.media)
            span = (e.hours, np.fmin.reduce(cat.start[own]), np.fmax.reduce(cat.finale[own]))
        lengths.append(int(length_bucket(np.array([span[0]]))[0]))
        ages.append(int(age_bucket(np.array([span[1]]), e.t)[0]))
        finales.append(int(finale_bucket(np.array([span[2]]), e.t)[0]))
        conts.append(bool(s.continuation[e.row]))
    listed = [
        (cat.position_of[x.media_id], x.priority, x.since, math.inf if x.until is None else x.until, x.tag)
        for x in listings if x.media_id in cat.position_of
    ]
    # Every stretch for every pick since the log began: index the stretches by anime if a long
    # log ever makes this show in a recompute.
    pick_listed = np.array([
        float(any(cat.media_row[p] == e.row for p, *_ in _active(listed, listed_from, e.t))) if e.t >= listed_from
        else math.nan
        for e in events
    ])
    runs: list[Run] = []
    for i, e in enumerate(events):
        if runs and runs[-1].row == e.row:
            runs[-1] = runs[-1]._replace(hours=runs[-1].hours + e.hours, last=i)
        else:
            runs.append(Run(e.row, e.t, e.hours, i, i))
    return Ledger(
        position=position, t=t, rating=ratings_, status=status, natural=events, runs=runs, start=start,
        pick_length=np.array(lengths, dtype=np.int64), pick_age=np.array(ages, dtype=np.int64),
        pick_finale=np.array(finales, dtype=np.int64),
        pick_cont=np.array(conts, dtype=bool), listed=listed, pick_listed=pick_listed, listed_from=listed_from,
        franchise={cat.row_of[a]: v for a, v in (franchise or {}).items() if a in cat.row_of},
    )


def _active(listed: list, listed_from: float, t: float) -> list[tuple[int, int, float, str | None]]:
    """The stretches on the list at `t`: none before `listed_from`, docs/features/recommender.md,
    "The ranking"."""
    if t < listed_from:
        return []
    return [(p, prio, since, tag) for p, prio, since, until, tag in listed if since <= t < until]


def listing(cat: Catalogue, led: Ledger, t: float) -> tuple[list[tuple[int, int, float, str | None]], np.ndarray, np.ndarray]:
    """The watchlist at `t`: its stretches then active (position, priority, since, tag), and
    per star the best priority (0 when unlisted) and when it was last listed or changed."""
    active = _active(led.listed, led.listed_from, t)
    priority = np.zeros(len(cat.anime_id), dtype=np.int64)
    touched = np.full(len(cat.anime_id), -math.inf)
    for p, prio, since, _ in active:
        r = cat.media_row[p]
        priority[r] = prio if priority[r] == 0 else min(priority[r], prio)
        touched[r] = max(touched[r], since)
    return active, priority, touched


# --- Can it be started tonight? ----------------------------------------------------------------
# The watchlist's readiness verdict, in the backend for the recommender:
# docs/features/readiness.md, "Where it is computed".

class ReadyItem(NamedTuple):
    """One media of the selection the verdict reads (`_verdicts` chooses it)."""
    main: bool
    phase: str  # "aired" | "airing" | "unaired"
    season_key: int | None
    watch_status: str | None
    total_watch_time: int | None


def next_season_key(t: float) -> int:
    """The `SEASON_KEY` of the season after the one `t` falls in; Fall rolls into the next
    Winter."""
    d = EPOCH + timedelta(days=_day(t))
    following = ((d.month - 1) // 3 + 1) % 4  # Fall wraps to 0
    return (d.year + (following == 0)) * 10 + following + 1


def media_class(item: ReadyItem, next_key: int) -> str:
    """aired, airing, soon (unaired, next season or earlier), later, or tba."""
    if item.phase != "unaired":
        return item.phase
    if item.season_key is None:
        return "tba"
    return "soon" if item.season_key <= next_key else "later"


def something_to_watch(items: list[ReadyItem], next_key: int) -> bool:
    """Test A of docs/features/readiness.md, "The verdict" — on its own because the
    recommender applies it whatever the verdict."""
    classes = [media_class(i, next_key) for i in items]
    waiting_on_unaired = any(c in ("soon", "later", "tba") for c in classes)
    return not waiting_on_unaired or any(
        c == "aired" and i.watch_status != "completed" for i, c in zip(items, classes, strict=True)
    )


def readiness(items: list[ReadyItem], franchise_airing: bool, franchise_upcoming_key: int | None, next_key: int) -> str:
    """ready, standalone, hot or waiting: tests A, B1 and B2 and the standalone rule."""
    classes = [media_class(i, next_key) for i in items]
    governing = [c for i, c in zip(items, classes, strict=True) if i.main] or classes
    nothing_listed_pending = not any(c in ("airing", "soon") for c in governing)
    franchise_blocks = franchise_airing or (franchise_upcoming_key is not None and franchise_upcoming_key <= next_key)
    standalone = franchise_blocks and any((i.total_watch_time or 0) >= STANDALONE_SECONDS for i in items)
    if not nothing_listed_pending or (franchise_blocks and not standalone):
        return "hot"
    if not something_to_watch(items, next_key):
        return "waiting"
    return "standalone" if standalone else "ready"


def _verdicts(
    cat: Catalogue, C: np.ndarray, led: Ledger, listed: np.ndarray, planned: np.ndarray, status_of: dict[int, str], t: float,
    *, full: bool = True,
) -> np.ndarray:
    """Each candidate's verdict, as docs/features/recommender.md, "Candidates", gives it. Without
    `full`, only whether it is waiting ("" otherwise): all a past moment's candidates need."""
    selection: dict[int, list[int]] = defaultdict(list)
    for p in listed.tolist():
        selection[int(cat.media_row[p])].append(p)
    next_key = next_season_key(t)
    out = []
    for r in C.tolist():
        items = [
            cat.ready[p]._replace(watch_status=status_of[p]) if p in status_of else cat.ready[p]
            for p in (selection[r] if planned[r] else cat.main_of[r])
        ]
        if not something_to_watch(items, next_key):
            out.append("waiting")
        else:
            out.append(readiness(items, *led.franchise.get(r, (False, None)), next_key) if full else "")
    return np.array(out, dtype="U10")


# --- What can be picked at a moment ---------------------------------------------------------------

class State(NamedTuple):
    candidate: np.ndarray  # per star
    continuation: np.ndarray
    planned: np.ndarray  # some listed media has aired: the list, not the main story, is the commitment
    hours: np.ndarray  # what picking it commits to
    start: np.ndarray  # the day that commitment's earliest season starts, NaN when unknown
    finale: np.ndarray  # the day its last season ends
    finale_dated: np.ndarray  # whether that day is dated (`Catalogue.finale_dated`)


def state(
    cat: Catalogue, t: float, rated: np.ndarray, status: np.ndarray, listed: np.ndarray | None = None,
) -> State:
    """Each star's standing at `t`, from the media rated before it (`rated`, catalogue
    positions, with each one's `status`) and the media listed at it. Who is a candidate:
    docs/features/recommender.md, "Candidates"."""
    n, day = len(cat.anime_id), _day(t)
    aired = np.where(np.isnan(cat.aired_day), ~cat.unaired, cat.aired_day <= day)
    aired_main = cat.main & aired

    def flag(positions: np.ndarray) -> np.ndarray:
        mask = np.zeros(len(cat.media_row), dtype=bool)
        mask[positions] = True
        return mask

    def per_star(mask: np.ndarray) -> np.ndarray:
        return np.bincount(cat.media_row[mask], minlength=n)

    unwatched = aired_main & ~flag(rated[status == "completed"])
    touched = per_star(flag(rated)) > 0
    has_main = per_star(aired_main) > 0
    dropped_main = per_star(cat.main & flag(rated[status == "dropped"])) > 0
    continuation = touched & ~dropped_main & (per_star(unwatched) > 0)
    candidate = (has_main & ~touched) | continuation
    commit = unwatched
    planned = np.zeros(n, dtype=bool)
    if listed is not None:
        on_list = flag(listed) & aired
        planned = per_star(on_list) > 0
        candidate = candidate | (planned & has_main)
        commit = np.where(planned[cat.media_row], on_list, unwatched)
    return State(candidate, continuation, planned, *_commitment(cat, commit, n))


def _commitment(cat: Catalogue, mask: np.ndarray, n: int) -> tuple[np.ndarray, ...]:
    """Per star, the hours, earliest start, last finale, and whether that finale is dated, of the media picking it starts:
    walking its masked media in order, everything up to the first standalone media, or that
    media alone when it comes first."""
    idx = np.flatnonzero(mask)
    hours = np.zeros(n)
    if not len(idx):
        return hours, np.full(n, math.nan), np.full(n, math.nan), np.zeros(n, dtype=bool)
    rows = cat.media_row[idx]
    alone = cat.standalone[idx]
    first = np.r_[True, rows[1:] != rows[:-1]]
    seen = np.cumsum(alone)
    before_group = np.maximum.accumulate(np.where(first, seen - alone, 0))
    opens_alone = alone[first][np.cumsum(first) - 1]
    take = first | (~opens_alone & (seen - before_group == 0))
    star, taken = rows[take], idx[take]
    np.add.at(hours, star, cat.hours[taken])
    start, finale = np.full(n, math.nan), np.full(n, math.nan)
    np.fmin.at(start, star, cat.start[taken])
    np.fmax.at(finale, star, cat.finale[taken])
    dated = np.zeros(n, dtype=bool)
    last = cat.finale[taken] == finale[star]
    np.logical_or.at(dated, star[last], cat.finale_dated[taken][last])
    return hours, start, finale, dated


# --- Features ------------------------------------------------------------------------------------------

class Decision(NamedTuple):
    rows: np.ndarray  # the candidates' star rows
    X: np.ndarray  # (candidates, features), standardised
    raw_knn: np.ndarray  # own-percentile kNN, for the explore slots
    listed: np.ndarray  # per candidate
    priority: np.ndarray  # best active priority, 0 when unlisted
    continuation: np.ndarray
    nearest_recent: np.ndarray  # star row of the recent pick nearest each candidate, -1 if none
    nearest_favourite: np.ndarray
    coverage: np.ndarray  # per star: the user's share of rated anime in its region
    age: np.ndarray  # per candidate: its release-age bucket (`age_bucket`)
    finale_day: np.ndarray  # its finale's day and whether that is dated, which a fresh pick names
    finale_dated: np.ndarray


def _rank(x: np.ndarray) -> np.ndarray:
    """1-based ranks, ties averaged — `scipy.stats.rankdata`'s default, kept here because
    importing `scipy.stats` costs ~0.5 s on the first request a process serves."""
    _, inverse, counts = np.unique(x, return_inverse=True, return_counts=True)
    ends = np.cumsum(counts)
    return (ends - (counts - 1) / 2)[inverse]


def _simrank(x: np.ndarray) -> np.ndarray:
    """1 for the nearest candidate down to 0 for the farthest, ties averaged."""
    if len(x) < 2:
        return np.zeros(len(x))
    return 1 - (_rank(x) - 1) / (len(x) - 1)


def _propensity(history: np.ndarray, current: np.ndarray, buckets: int) -> np.ndarray:
    """How much more than availability the user's recent picks favour each candidate's
    bucket: recency-weighted shares, pulled toward availability, over availability."""
    available = np.bincount(current, minlength=buckets) / max(len(current), 1)
    if not len(history):
        return np.zeros(len(current))
    weights = 0.5 ** (np.arange(len(history)) / PROPENSITY_HALF_LIFE)
    picked = np.bincount(history[::-1], weights=weights, minlength=buckets)
    share = (picked + PROPENSITY_PRIOR * available) / (weights.sum() + PROPENSITY_PRIOR)
    return np.log(np.maximum(share, 1e-9) / np.maximum(available, 1e-9))[current]


def _due(values: list[list[int]], times: np.ndarray, t: float, candidate: list[list[int]]) -> tuple:
    """Events and days since the user last picked each candidate's value of one facet,
    over that value's usual gap (pulled toward the facet's pooled gap), and whether they
    never did. Harness only. `values[i]` are pick i's values,
    `candidate[c]` candidate c's; the max over a candidate's values is taken."""
    nh = len(values)
    at: dict[int, list[int]] = defaultdict(list)
    for i, vs in enumerate(values):
        for v in set(vs):
            at[v].append(i)
    gaps_ev = [g for js in at.values() for g in np.diff(js)]
    gaps_day = [g for js in at.values() for g in np.diff(times[js]) / DAY]
    pooled_ev = float(np.mean(gaps_ev)) if gaps_ev else float(nh)
    pooled_day = float(np.mean(gaps_day)) if gaps_day else (t - times[0]) / DAY if nh else 1.0
    score: dict[int, tuple[float, float]] = {}
    for v, js in at.items():
        d_ev, d_day = np.diff(js), np.diff(times[js]) / DAY
        mean_ev = (d_ev.sum() + DUE_PRIOR * pooled_ev) / (len(d_ev) + DUE_PRIOR)
        mean_day = max((d_day.sum() + DUE_PRIOR * pooled_day) / (len(d_day) + DUE_PRIOR), 0.5)
        score[v] = (math.log1p((nh - js[-1]) / mean_ev), math.log1p((t - times[js[-1]]) / DAY / mean_day))
    out = np.full((len(candidate), 3), [math.log(2), math.log(2), 1.0])
    for c, own in enumerate(candidate):
        hits = [score[v] for v in own if v in score]
        if hits:
            out[c] = [max(h[0] for h in hits), max(h[1] for h in hits), 0.0]
    return out[:, 0], out[:, 1], out[:, 2]


def decide(cat: Catalogue, led: Ledger, t: float, *, hot: bool = True, harness: bool = False) -> Decision:
    """The candidates at `t` and their features, from the history before it. Who is one:
    docs/features/recommender.md, "Candidates". `harness` also computes the families the
    ranking doesn't read."""
    before = led.t < t
    rated, status = led.position[before], led.status[before]
    dropped = status == "dropped"
    listed_now, priority, touched = listing(cat, led, t)
    listed_positions = np.array([p for p, *_ in listed_now], dtype=np.int64)
    s = state(cat, t, rated, status, listed_positions)
    C = np.flatnonzero(s.candidate)
    verdicts = _verdicts(cat, C, led, listed_positions, s.planned, dict(zip(rated.tolist(), status.tolist(), strict=True)), t)
    C = C[(verdicts != "waiting") & (hot | (verdicts != "hot"))]
    n = len(C)
    X = np.zeros((n, len(NAMES)))
    if not n:
        empty = np.zeros(0, dtype=np.int64)
        return Decision(
            C, X, np.zeros(0), np.zeros(0, bool), empty, np.zeros(0, bool), empty, empty, np.zeros(len(cat.anime_id)),
            empty, np.zeros(0), np.zeros(0, bool),
        )
    picks = [e for e in led.natural if e.t < t]
    nh = len(picks)
    hist_rows = np.array([e.row for e in picks], dtype=np.int64)
    lengths, ages = led.pick_length[:nh], led.pick_age[:nh]
    hours_c = s.hours[C]
    len_c, age_c = length_bucket(hours_c), age_bucket(s.start[C], t)
    finale_c = finale_bucket(s.finale[C], t)

    # Taste: the user's anime-level mean scores as own percentiles, a dropped media held to
    # their tenth percentile.
    scores = led.rating[before]
    if len(scores):
        scores[dropped] = np.minimum(scores[dropped], np.percentile(scores, 10))
    RA, rated_at = np.unique(cat.media_row[rated], return_inverse=True)
    pct = np.zeros(0)
    if len(RA):
        mean_score = np.bincount(rated_at, weights=scores) / np.bincount(rated_at)
        pct = (_rank(mean_score) - 0.5) / len(RA)
    own_pct = np.full(len(cat.anime_id), 0.5)
    own_pct[RA] = pct

    # Every rated anime against every candidate. A natural pick is always rated before `t`,
    # so the recent picks are rows of the same block.
    D = distances(cat.features[RA], cat.uncertainty[RA], cat.features[C], cat.uncertainty[C])
    D[RA[:, None] == C[None, :]] = math.inf
    latest = hist_rows[::-1][:RECENT]

    # The recent picks, nearest first; continuing a pick is the closest thing to it.
    DH = D[np.searchsorted(RA, latest)]
    DH[latest[:, None] == C[None, :]] = -1
    recent = [_simrank(d) for d in DH]
    for k in range(min(LAGS, nh)):
        X[:, COLUMN[f"F1_sim_lag{k + 1}"]] = recent[k]
    if recent:
        w = 0.5 ** (np.arange(len(recent)) / RECENT_HALF_LIFE)
        X[:, COLUMN["F1_sim_decay10"]] = np.average(recent, axis=0, weights=w)
    nearest_recent = latest[DH.argmin(axis=0)] if nh else np.full(n, -1, dtype=np.int64)

    G, S = cat.genres[C], cat.studios[C]
    G_size = G.sum(axis=1)
    for k in range(min(LAGS, nh)):
        p = hist_rows[-1 - k]
        inter = G[:, cat.genres[p]].sum(axis=1)
        lag = k + 1
        X[:, COLUMN[f"F2_sector_lag{lag}"]] = cat.sector[C] == cat.sector[p]
        X[:, COLUMN[f"F2_region_lag{lag}"]] = cat.region[C] == cat.region[p]
        X[:, COLUMN[f"F2_genreJac_lag{lag}"]] = inter / np.maximum(G_size + cat.genres[p].sum() - inter, 1)
        X[:, COLUMN[f"F2_studio_lag{lag}"]] = S[:, cat.studios[p]].any(axis=1)
        X[:, COLUMN[f"F2_len_lag{lag}"]] = len_c == lengths[-1 - k]
        X[:, COLUMN[f"F2_age_lag{lag}"]] = age_c == ages[-1 - k]

    times = np.array([e.t for e in picks])
    if harness and nh:
        genre_ids = [np.flatnonzero(cat.genres[r]).tolist() for r in hist_rows]
        for facet, pick_values, cand_values in (
            ("sector", cat.sector[hist_rows], cat.sector[C]),
            ("region", cat.region[hist_rows], cat.region[C]),
            ("len", lengths, len_c),
            ("age", ages, age_c),
        ):
            ev, days, never = _due([[int(v)] for v in pick_values], times, t, [[int(v)] for v in cand_values])
            X[:, COLUMN[f"F3_due_{facet}_ev"]] = ev
            X[:, COLUMN[f"F3_due_{facet}_days"]] = days
            X[:, COLUMN[f"F3_never_{facet}"]] = never
        ev, days, never = _due(genre_ids, times, t, [np.flatnonzero(g).tolist() for g in G])
        X[:, COLUMN["F3_due_genre_ev"]], X[:, COLUMN["F3_due_genre_days"]] = ev, days
        X[:, COLUMN["F3_never_genre"]] = never
        last, prior = slice(max(nh - TREND_RECENT, 0), nh), slice(max(nh - TREND_RECENT - TREND_BEFORE, 0), max(nh - TREND_RECENT, 0))
        if prior.stop > prior.start:
            def share(values: np.ndarray, current: np.ndarray, window: slice) -> np.ndarray:
                return (current[:, None] == values[window][None, :]).mean(axis=1)

            X[:, COLUMN["F4_trend_sector"]] = share(cat.sector[hist_rows], cat.sector[C], last) - share(cat.sector[hist_rows], cat.sector[C], prior)
            X[:, COLUMN["F4_trend_len"]] = share(lengths, len_c, last) - share(lengths, len_c, prior)
            frac = cat.genres[hist_rows[last]].mean(axis=0) - cat.genres[hist_rows[prior]].mean(axis=0)
            X[:, COLUMN["F4_trend_genre"]] = (G * frac).sum(axis=1) / np.maximum(G_size, 1)

    nearest_favourite = np.full(n, -1, dtype=np.int64)
    X[:, COLUMN["F5_knn_pct"]] = 0.5
    if len(RA):
        k = min(KNN, len(RA))
        X[:, COLUMN["F5_knn_pct"]] = pct[np.argpartition(D, k - 1, axis=0)[:k]].mean(axis=0)
        favourites = np.flatnonzero(pct >= FAVOURITE)
        if len(favourites):
            DF = D[favourites]
            X[:, COLUMN["F5_top20_sim"]] = _simrank(DF.min(axis=0))
            nearest_favourite = RA[favourites[DF.argmin(axis=0)]]
    X[:, COLUMN["F5_mal"]] = cat.mal[C]
    X[:, COLUMN["F5_mal_missing"]] = cat.mal_missing[C]
    X[:, COLUMN["F5_logvotes"]] = cat.votes[C]

    X[:, COLUMN["F6_loglen"]] = np.log1p(hours_c)
    X[:, COLUMN["F6_long"]] = hours_c >= LONG_HOURS
    if harness and nh:
        hp = np.array([e.hours for e in picks])
        load7 = hp[times >= t - 7 * DAY].sum()
        days_p = np.floor(times / DAY).astype(np.int64)
        roll = [hp[(days_p >= d - 6) & (days_p <= d)].sum() for d in range(days_p[0], _day(t))]
        med = float(np.median(roll)) if roll else load7
        long_t = times[hp >= LONG_HOURS]
        m_load = (math.log((load7 + 1) / (med + 1)) - LOAD_MEAN) / LOAD_SD
        m_long = (math.log1p((t - (long_t[-1] if len(long_t) else times[0])) / DAY) - LONG_MEAN) / LONG_SD
        X[:, COLUMN["F6_loglen_x_load"]] = _z(X[:, COLUMN["F6_loglen"]]) * m_load
        X[:, COLUMN["F6_long_x_days"]] = _z(X[:, COLUMN["F6_long"]]) * m_long

    cont = s.continuation[C]
    X[:, COLUMN["F7_is_cont"]] = cont
    X[:, COLUMN["F7_own_pct"]] = cont * (own_pct[C] - 0.5)
    last_seen = np.full(len(cat.anime_id), -math.inf)
    np.maximum.at(last_seen, cat.media_row[rated], led.t[before])
    X[:, COLUMN["F7_log_days_since"]] = np.where(cont, np.log1p(np.maximum((t - last_seen[C]) / DAY, 0)), 0.0)

    X[:, COLUMN["F8_age_propensity"]] = _propensity(ages, age_c, 7)
    X[:, COLUMN["F9_len_propensity"]] = _propensity(lengths, len_c, len(LENGTH_EDGES) + 1)
    X[:, COLUMN["F10_finale_propensity"]] = _propensity(led.pick_finale[:nh], finale_c, len(FINALE_EDGES) + 2)

    pr = priority[C]
    on_list = pr > 0
    for level in (1, 2, 3):
        X[:, COLUMN[f"W_p{level}"]] = pr == level
    X[:, COLUMN["W_log_age"]] = np.where(on_list, np.log1p(np.maximum(t - touched[C], 0) / DAY), 0.0)
    pace = max(sum(1 for e in picks if e.t >= t - 30 * DAY), 1)
    X[:, COLUMN["W_backlog"]] = np.where(on_list, math.log(max(int((priority > 0).sum()) / pace, 1e-9)), 0.0)

    raw_knn = X[:, COLUMN["F5_knn_pct"]].copy()
    scaled = X[:, SCALED]
    mean, sd = scaled.mean(axis=0), scaled.std(axis=0)
    X[:, SCALED] = np.where(sd > 0, (scaled - mean) / np.where(sd > 0, sd, 1), 0.0)

    size = np.bincount(cat.region)
    coverage = (np.bincount(cat.region[RA], minlength=len(size)) / np.maximum(size, 1))[cat.region]
    return Decision(
        C, X, raw_knn, on_list, pr, cont, nearest_recent, nearest_favourite, coverage, age_c,
        s.finale[C], s.finale_dated[C],
    )


def _z(x: np.ndarray) -> np.ndarray:
    if not len(x):
        return x
    sd = x.std()
    return (x - x.mean()) / sd if sd > 0 else np.zeros(len(x))


def weight_vector(weights: dict[str, float]) -> np.ndarray:
    return np.array([weights.get(name, 0.0) for name in NAMES])


# --- The row --------------------------------------------------------------------------------------------

def caps(led: Ledger) -> tuple[int, int]:
    """How many listed anime and continuations each window of the row holds at most:
    docs/features/recommender.md, "The row"."""
    known = ~np.isnan(led.pick_listed)
    p_listed = (led.pick_listed[known].sum() + CAP_PRIOR * POOLED_LISTED) / (known.sum() + CAP_PRIOR)
    n = len(led.pick_cont)
    p_cont = (led.pick_cont.sum() + CAP_PRIOR * POOLED_CONTINUATION) / (n + CAP_PRIOR)
    return round(ROW * p_listed), round(ROW * p_cont)


def _reasons(dec: Decision, w: np.ndarray) -> list[str]:
    kinds = list(_REASON_COLUMNS)
    contribution = np.stack([dec.X[:, _REASON_COLUMNS[k]] @ w[_REASON_COLUMNS[k]] for k in kinds], axis=1)
    best = contribution.argmax(axis=1)
    return [kinds[b] if contribution[i, b] > 0 else "popular" for i, b in enumerate(best)]


_AGE, _FINALE = COLUMN["F8_age_propensity"], COLUMN["F10_finale_propensity"]


# The age tier a fresh pick names: by release-age bucket, and for a finale over a month back by
# the days since it, cut at a year and then where `ERA_DAYS` cuts release age.
_AGE_TIER = ("year", "year", "2y", "5y", "10y", "old")
_FINALE_TIER = ("year", "2y", "5y", "10y", "old")
_FINALE_TIER_DAYS = (FINALE_EDGES[3], *ERA_DAYS)


def fresh_detail(dec: Decision, w: np.ndarray, i: int, t: float) -> str | None:
    """What a fresh pick is fresh by, for its detail: its release age or its finale, whichever
    adds more to its score — `started-<tier>` or `finished-<tier>`, the tiers running `month`,
    `year`, `2y`, `5y`, `10y`, `old`. Besides those: `airing`; a finale due within the week,
    `soon` when dated and `expected` when estimated; a dated finale in the last month,
    `finished:` and its day. None when unknown."""
    if w[_AGE] * dec.X[i, _AGE] >= w[_FINALE] * dec.X[i, _FINALE]:
        bucket = int(dec.age[i])
        return None if bucket == 6 else f"started-{_AGE_TIER[bucket]}"
    day, dated = float(dec.finale_day[i]), bool(dec.finale_dated[i])
    since = _day(t) - day
    if math.isnan(since):
        return None
    if since <= FINALE_EDGES[0]:
        return "airing"
    if since <= 0:
        return "soon" if dated else "expected"
    if since <= FINALE_EDGES[1]:
        return f"finished:{EPOCH + timedelta(days=int(day))}" if dated else "finished-month"
    return f"finished-{_FINALE_TIER[bisect_left(_FINALE_TIER_DAYS, since)]}"


def slate(score: np.ndarray, dec: Decision, cat: Catalogue, listed_cap: int, cont_cap: int) -> tuple[np.ndarray, np.ndarray]:
    """The stored order: the model's order, walked in windows of `ROW` with at most
    `listed_cap` listed anime, `cont_cap` continuations and `REGION_CAP` per region each,
    and the explore slots filled from the user's least-covered regions. Returns the
    candidates' positions in rank order and which of them took an explore slot."""
    n = len(score)
    order = np.argsort(-score, kind="stable").tolist()
    regions = cat.region[dec.rows].tolist()
    is_listed, is_cont = dec.listed.tolist(), dec.continuation.tolist()
    low = dec.coverage[dec.rows] <= np.quantile(np.unique(dec.coverage), EXPLORE_COVERAGE)
    pool = np.flatnonzero(~dec.listed & ~dec.continuation & low)
    enjoyment = _z(dec.raw_knn[pool]) + _z(cat.mal[dec.rows[pool]]) + _z(dec.X[pool, COLUMN["F9_len_propensity"]])
    explore_order = pool[np.argsort(-enjoyment, kind="stable")].tolist()
    placed = [False] * n
    explored = np.zeros(n, dtype=bool)
    out: list[int] = []
    # Each window is one pass over the order, so a capped anime is skipped once per window
    # rather than once per tile.
    while len(out) < n:
        size = min(ROW, n - len(out))
        per_region: dict[int, int] = defaultdict(int)
        slots: dict[int, int] = {}
        for slot in (s for s in EXPLORE_SLOTS if s <= size):
            pick = next((i for i in explore_order if not placed[i] and per_region[regions[i]] < REGION_CAP), None)
            if pick is not None:
                placed[pick] = explored[pick] = True
                per_region[regions[pick]] += 1
                slots[slot] = pick
        need = size - len(slots)
        main: list[int] = []
        listed_n = cont_n = 0
        for i in order:
            if len(main) == need:
                break
            if placed[i] or per_region[regions[i]] >= REGION_CAP:
                continue
            if (is_listed[i] and listed_n >= listed_cap) or (is_cont[i] and cont_n >= cont_cap):
                continue
            placed[i] = True
            main.append(i)
            per_region[regions[i]] += 1
            listed_n += is_listed[i]
            cont_n += is_cont[i]
        for i in order:  # caps too tight for what is left: fill in plain order
            if len(main) == need:
                break
            if not placed[i]:
                placed[i] = True
                main.append(i)
        window = iter(main)
        out.extend(slots[slot] if slot in slots else next(window) for slot in range(1, size + 1))
        order = [i for i in order if not placed[i]]
        explore_order = [i for i in explore_order if not placed[i]]
    ranked = np.array(out, dtype=np.int64)
    return ranked, explored[ranked]


def ranking_score(dec: Decision, w: np.ndarray) -> np.ndarray:
    """The logit plus the enjoyment tilt."""
    return dec.X @ w + ALPHA * dec.X[:, COLUMN["F5_knn_pct"]]


def recommend(
    cat: Catalogue, led: Ledger, now: float, weights: dict[str, float] | None = None, *, hot: bool = True,
) -> list[Pick]:
    """The user's whole ranking at `now`: every candidate, in the row's order, with the
    reason it is there."""
    dec = decide(cat, led, now, hot=hot)
    if not len(dec.rows):
        return []
    w = weight_vector(WEIGHTS if weights is None else weights)
    score = ranking_score(dec, w)
    reasons = _reasons(dec, w)
    order, explored = slate(score, dec, cat, *caps(led))
    picks = []
    for rank, (i, explore) in enumerate(zip(order.tolist(), explored.tolist(), strict=True), start=1):
        kind = "explore" if explore else "continue" if dec.continuation[i] else reasons[i]
        ref = None
        if kind == "recent" and dec.nearest_recent[i] >= 0:
            ref = int(cat.anime_id[dec.nearest_recent[i]])
        elif kind == "favourite" and dec.nearest_favourite[i] >= 0:
            ref = int(cat.anime_id[dec.nearest_favourite[i]])
        detail = f"P{dec.priority[i]}" if kind == "watchlist" else fresh_detail(dec, w, i, now) if kind == "fresh" else None
        picks.append(Pick(int(cat.anime_id[dec.rows[i]]), rank, kind, ref, detail))
    return picks


# --- The observed-over-expected model -------------------------------------------------------------
# Every number is a per-user estimate with a meaning: per factor, how much more often the user
# picked a class than chance among what was available at each past pick would have,
# λ = (O + κ·m)/(E + κ), shrunk toward a prior m by κ expected picks. Factors are estimated in
# `ORDER`, each one's E under the ones before it, so each carries only what they leave
# unexplained. `rank` is its entry point; the constants are set by eye on the row, not fitted, and
# the reasoning behind each is in compound-docs/2026-11-12-v0.16.6-recommender.md, "The rework".

KAPPA_TASTE = 2.0  # κ for a factor whose prior is flat (×1)
KAPPA_STRUCT = 1.0  # κ for a factor with a population prior: the user's own picks take over sooner
PRIORITY_PRIOR = (0.5, 20.0, 6.0, 2.0)  # unlisted, high, medium, low
CONTINUATION_PRIOR = (1.0, 3.0)  # fresh start, continuation
FINALE_PRIOR = ((30, 10.0), (90, 3.0), (365, 1.0), (math.inf, 0.5))  # days since the finale → lift
ENTRY_AGE_PRIOR = ((1, 10.0), (30, 2.0))  # runs since listed → lift, log-linear between
BINGE_PRIOR = (3.0, 2.0)  # Beta(went straight on, did not)
MIN_HOURS = 0.05  # a length's floor, so its log stays finite
# The Top N% bands, and the fixed lift each gives every candidate (unscored last): a new or light
# user gets "new but not bad" until their own MAL residual takes over.
MAL_BANDS = (5, 10, 20, 35, 50, 75, 85)
SITE_RANK = (3.0, 2.2, 1.6, 1.2, 1.0, 1.0, 0.6, 1 / 3, 1 / 5)
MAL_SOFT = 2.5  # Top N% points each band edge ramps over, either side
LENGTH_BUCKETS = (5.0, 10.0)  # hours: the edges of the buckets the length dueness reads
LENGTH_SOFT = 1.0  # hours each bucket edge ramps over, either side
# Kernel widths, each about one step a person would notice: finale on log(days + 8), release on
# years² (recent years blur into one era, the past spreads out), length on log hours, entry age
# and momentum on log(1 + runs), dueness on log(runs since × rate).
BANDWIDTH = {"finale": 0.5, "release": 10.0, "length": 0.35, "entry_age": 0.5, "momentum": 0.5, "dueness": 0.4}
AIRING_AHEAD = 7  # days: a finale further ahead reads as airing
# Recency weights: runs within `RECENT_RUNS[0]` of the decision, then up to `RECENT_RUNS[1]`, then
# older runs with the import.
RECENT_RUNS = (10, 50)
RECENCY = (1.0, 0.5, 0.25)
BONUS = {"predicted_score": 1.5, "favourite": 1.3, "hidden_gem": 1.3}
FAVOURITE_NEIGHBOURS = 10  # the candidates nearest each favourite that read as near it
LINE_FLOOR = (1.2, 0.83)  # a concept between these multipliers is no reason
LINES = 5
NOT_RECOMMENDED = 10  # this many times less likely than a random candidate

ORDER = (
    "priority", "list", "entry_age", "continuation", "momentum", "finale_fresh", "finale_sequel",
    "release", "genre", "sector", "region", "length", "site", "mal",
)
TASTE = ("release", "genre", "sector", "region", "length", "mal")  # counted in the import too
# A continuation's kind was decided when its first part started: these read ×1 on one, and are
# estimated over fresh starts only. Each finale curve reads only its own kind.
FRESH_SIDE = frozenset({"release", "genre", "sector", "region", "mal", "finale_fresh"})
DUE = ("genre", "sector", "region", "length", "list", "mal", "release", "finale_fresh", "finale_sequel", "continuation")
CONCEPTS = (
    "watchlist", "continuation", "finale", "release", "genre", "galaxy", "length", "mal",
    "predicted_score", "favourite", "hidden_gem", "next_part",
)
CONCEPT = {
    "priority": "watchlist", "list": "watchlist", "entry_age": "watchlist", "continuation": "continuation",
    "momentum": "continuation", "finale_fresh": "finale", "finale_sequel": "finale", "release": "release",
    "genre": "genre", "sector": "galaxy", "region": "galaxy", "length": "length", "site": "mal", "mal": "mal",
}


class _Grid:
    """A uniform grid under a Gaussian kernel of sd `bw`, peak 1: a pick counts 1 at its own value
    and less, with distance, at its neighbours'."""

    def __init__(self, lo: float, hi: float, bw: float):
        self.lo, self.bw, self.step = lo, bw, bw / 4
        self.g = np.arange(lo, hi + self.step / 2, self.step)
        half = math.ceil(4 * bw / self.step)
        self.taps = np.exp(-0.5 * ((np.arange(-half, half + 1) * self.step) / bw) ** 2)

    def density(self, u: np.ndarray, w: np.ndarray | None = None) -> np.ndarray:
        n = len(self.g)
        if not len(u):
            return np.zeros(n)
        w = np.ones(len(u)) if w is None else w
        pos = np.clip((u - self.lo) / self.step, 0, n - 1)
        i = np.minimum(np.floor(pos).astype(np.int64), n - 2)
        f = pos - i
        hist = np.bincount(i, w * (1 - f), minlength=n) + np.bincount(i + 1, w * f, minlength=n)
        return np.convolve(hist, self.taps, mode="same")

    def at(self, curve: np.ndarray, u: np.ndarray) -> np.ndarray:
        return np.interp(u, self.g, curve)


# Per factor, both finale curves on one grid. Lowercase: `version` hashes the constants, and a
# grid's repr names its address.
_finale_grid = _Grid(0, 10.5, BANDWIDTH["finale"])
_grid = {
    "entry_age": _Grid(0, 7, BANDWIDTH["entry_age"]), "momentum": _Grid(0, 7, BANDWIDTH["momentum"]),
    "finale_fresh": _finale_grid, "finale_sequel": _finale_grid, "release": _Grid(0, 5000, BANDWIDTH["release"]),
    "length": _Grid(-3, 7.5, BANDWIDTH["length"]), "dueness": _Grid(-10, 8, BANDWIDTH["dueness"]),
}
_SITE_LOG = np.log(SITE_RANK)
_FLOOR_LOG = tuple(math.log(x) for x in LINE_FLOOR)


def _soft_classes(x: np.ndarray, edges, half: float) -> np.ndarray:
    """Membership in the classes `edges` cut, each edge a linear ramp over ±`half`."""
    F = np.stack([np.clip((x - (e - half)) / (2 * half), 0, 1) for e in edges], 1)
    W = np.empty((len(x), len(edges) + 1))
    W[:, 0] = 1 - F[:, 0]
    W[:, 1:-1] = F[:, :-1] - F[:, 1:]
    W[:, -1] = F[:, -1]
    return np.nan_to_num(W)


def _onehot(ix: np.ndarray, k: int) -> np.ndarray:
    W = np.zeros((len(ix), k))
    ok = ix >= 0
    W[np.flatnonzero(ok), ix[ok]] = 1
    return W


def _kvec(grid: _Grid, u: np.ndarray, cls: np.ndarray, extra: int, w: np.ndarray | None = None) -> np.ndarray:
    """Kernel mass on the grid for the items with `cls` < 0, and one class each past it for the rest."""
    w = np.ones(len(u)) if w is None else w
    on = cls < 0
    v = np.zeros(len(grid.g) + extra)
    v[: len(grid.g)] = grid.density(u[on], w[on])
    if extra and (~on).any():
        v[len(grid.g):] = np.bincount(cls[~on], w[~on], minlength=extra)
    return v


def _klog(grid: _Grid, loglam: np.ndarray, u: np.ndarray, cls: np.ndarray) -> np.ndarray:
    G = len(grid.g)
    out = grid.at(loglam[:G], np.where(cls < 0, u, grid.lo))
    out[cls >= 0] = loglam[G + cls[cls >= 0]]
    return out


def genre_reduce(G: np.ndarray, loglam: np.ndarray) -> np.ndarray:
    """A candidate's genres as one log λ: their mean weighted by |log λ|, so a neutral genre is
    silent — BL ×10, Comedy ×1, Romance ×2 read ×6.9."""
    L = G * loglam[None, :]
    den = np.abs(L).sum(1)
    return np.where(den > 0, (np.abs(L) * L).sum(1) / np.where(den > 0, den, 1), 0.0)


def _release_u(start: np.ndarray, t: float) -> tuple[np.ndarray, np.ndarray]:
    """Years since a release start, squared; class 0 when the start is unknown."""
    y = np.maximum((_day(t) - start) / 365.25, 0)
    return np.nan_to_num(y ** 2), np.where(np.isnan(start), 0, -1)


def _finale_u(finale: np.ndarray, t: float) -> tuple[np.ndarray, np.ndarray]:
    """log(days since the finale + 8), a finale within the week reading fresh; class 0 airing (the
    finale further ahead), 1 unknown."""
    since = _day(t) - finale
    cls = np.where(np.isnan(since), 1, np.where(since < -AIRING_AHEAD, 0, -1))
    return np.log(np.nan_to_num(np.maximum(since, -AIRING_AHEAD), nan=0, neginf=0) + 8), cls


def _finale_prior() -> np.ndarray:
    """`FINALE_PRIOR`'s steps as a smooth curve over the finale grid, then airing and unknown at 1."""
    g = _finale_grid
    days = np.exp(g.g) - 8
    step = np.full(len(g.g), math.log(FINALE_PRIOR[-1][1]))
    for edge, lift in reversed(FINALE_PRIOR):
        step[days <= edge] = math.log(lift)
    pad = len(g.taps) // 2
    smooth = np.convolve(np.pad(step, pad, mode="edge"), g.taps / g.taps.sum(), mode="valid")
    return np.r_[np.exp(smooth), 1.0, 1.0]


def _entry_age_prior() -> np.ndarray:
    (r0, m0), (r1, m1) = ENTRY_AGE_PRIOR
    return np.exp(np.interp(_grid["entry_age"].g, [math.log1p(r0), math.log1p(r1)], [math.log(m0), math.log(m1)]))


def _norm(logw: np.ndarray) -> np.ndarray:
    w = np.exp(logw - logw.max())
    return w / w.sum()


def _centre(ll: np.ndarray, w: np.ndarray, groups: np.ndarray) -> np.ndarray:
    """Divide λ by its `w`-weighted mean within each group, so a fixed shape moves no group as a
    whole: site rank must not lift sequels, which mostly exist for shows that did well."""
    out = ll.copy()
    for g in np.unique(groups).tolist():
        sub = groups == g
        out[sub] -= math.log(float((w[sub] * np.exp(out[sub])).sum() / w[sub].sum()))
    return out


def own_percentiles(cat: Catalogue, rated: np.ndarray, scores: np.ndarray, dropped: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The anime the user rated (star rows), and per star their mean score as an own percentile —
    a dropped media held to their tenth percentile, an unrated anime at 0.5."""
    own = np.full(len(cat.anime_id), 0.5)
    if len(scores):
        scores = np.where(dropped, np.minimum(scores, np.percentile(scores, 10)), scores)
    RA, rated_at = np.unique(cat.media_row[rated], return_inverse=True)
    if len(RA):
        mean_score = np.bincount(rated_at, weights=scores) / np.bincount(rated_at)
        own[RA] = (_rank(mean_score) - 0.5) / len(RA)
    return RA, own


class _Tally:
    """One factor's O and E, summed per run: λ at any decision pools them with `RECENCY`'s
    weights, and a taste facet's import at the oldest weight, under one shrinkage toward the
    prior — so a window counts by its own evidence and nothing is shrunk twice."""

    def __init__(self, prior, kappa: float, runs: int):
        self.prior = np.asarray(prior, dtype=float)
        self.kappa = kappa
        self.O = np.zeros((runs + 1, len(self.prior)))
        self.E = np.zeros_like(self.O)

    def record(self, j: int, obs=0.0, exp=0.0) -> None:
        self.O[j + 1] = self.O[j] + obs
        self.E[j + 1] = self.E[j] + exp

    def pooled(self, j: int, imported: tuple[np.ndarray, np.ndarray] | None = None) -> tuple[np.ndarray, np.ndarray]:
        a, b = max(j - RECENT_RUNS[1], 0), max(j - RECENT_RUNS[0], 0)
        recent, middle, old = RECENCY
        obs = old * self.O[a] + middle * (self.O[b] - self.O[a]) + recent * (self.O[j] - self.O[b])
        exp = old * self.E[a] + middle * (self.E[b] - self.E[a]) + recent * (self.E[j] - self.E[b])
        if imported is not None:
            obs, exp = obs + old * imported[0], exp + old * imported[1]
        return obs, exp

    def lam(self, j: int, imported=None, prior: np.ndarray | None = None) -> np.ndarray:
        m = self.prior if prior is None else prior
        obs, exp = self.pooled(j, imported)
        return (obs + self.kappa * m) / (exp + self.kappa)


class _Moment(NamedTuple):
    t: float
    C: np.ndarray  # the candidates' star rows
    verdict: np.ndarray  # judged only at now: before it, "" for every candidate
    s: State
    priority: np.ndarray  # per star, 0 unlisted
    touched: np.ndarray  # per star, when last listed or changed
    tag_of: dict[int, int]  # per listed star, the index of its best entry's list
    rated: np.ndarray
    status: np.ndarray
    before: np.ndarray


def _moment(cat: Catalogue, led: Ledger, t: float, exclude: int | None, tag_ix: dict[str, int], *, now: bool) -> _Moment:
    """The candidates at `t` as `decide` finds them, hot ones kept for the tiers, less `exclude`:
    whether the user went straight on after a run is the binge rate's question, not theirs. Only
    `now`'s are judged whole: before it, a verdict only tells waiting apart."""
    before = led.t < t
    rated, status = led.position[before], led.status[before]
    active, priority, touched = listing(cat, led, t)
    lp = np.array([p for p, *_ in active], dtype=np.int64)
    s = state(cat, t, rated, status, lp)
    C = np.flatnonzero(s.candidate)
    v = _verdicts(cat, C, led, lp, s.planned, dict(zip(rated.tolist(), status.tolist(), strict=True)), t, full=now)
    keep = v != "waiting"
    if exclude is not None:
        keep &= exclude != C
    best: dict[int, tuple] = {}
    for p, prio, since, tag in active:
        r = int(cat.media_row[p])
        key = (prio, -since)
        if r not in best or key < best[r][0]:
            best[r] = (key, tag_ix[tag or ""])
    return _Moment(t, C[keep], v[keep], s, priority, touched, {r: b[1] for r, b in best.items()}, rated, status, before)


def _import_level(cat: Catalogue, rows: np.ndarray, days: np.ndarray) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """The taste facets' O and E over the import: each anime rated outside the natural order, on
    the day it was first rated, against the catalogue aired by then, each facet's E weighted by
    the import's λ of the facets before it (MAL's under the fixed site rank too)."""
    by_day: dict[int, list[int]] = defaultdict(list)
    for r, d in zip(rows.tolist(), days.tolist(), strict=True):
        by_day[d].append(r)
    days_: list[dict] = []
    for d, rs in by_day.items():
        idx = np.flatnonzero(cat.first_aired <= d)
        if len(idx):
            days_.append({
                "idx": idx, "rs": np.array(rs, dtype=np.int64), "logW": np.zeros(len(idx)),
                "rel": _release_u(cat.story_start[idx], d * DAY), "rel_a": _release_u(cat.story_start[rs], d * DAY),
            })
    nS, nR = int(cat.sector_ix.max(initial=-1)) + 1, int(cat.region_ix.max(initial=-1)) + 1
    out: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for f in TASTE:
        if f == "mal":
            for x in days_:
                x["logW"] = x["logW"] + cat.mal_band[x["idx"]] @ _SITE_LOG
        obs: np.ndarray | float = 0.0
        exp: np.ndarray | float = 0.0
        for x in days_:
            idx, rs, w = x["idx"], x["rs"], _norm(x["logW"])
            m = len(rs)
            if f == "release":
                (ua, ca), (uc, cc) = x["rel_a"], x["rel"]
                obs = obs + _kvec(_grid["release"], ua, ca, 1)
                exp = exp + m * _kvec(_grid["release"], uc, cc, 1, w)
            elif f == "sector":
                obs = obs + _onehot(cat.sector_ix[rs], nS).sum(0)
                exp = exp + m * np.bincount(cat.sector_ix[idx], w, minlength=nS)
            elif f == "region":
                obs = obs + _onehot(cat.region_ix[rs], nR).sum(0)
                within = np.zeros((nS, nR))
                np.add.at(within, (cat.sector_ix[idx], cat.region_ix[idx]), w)
                within /= np.maximum(within.sum(1, keepdims=True), 1e-300)
                exp = exp + within[cat.sector_ix[rs]].sum(0)
            elif f == "genre":
                obs = obs + cat.genres[rs].sum(0)
                exp = exp + m * (cat.genres[idx] * w[:, None]).sum(0)
            elif f == "length":
                obs = obs + _grid["length"].density(np.log(cat.story_hours[rs]))
                exp = exp + m * _grid["length"].density(np.log(cat.story_hours[idx]), w)
            else:
                obs = obs + cat.mal_band[rs].sum(0)
                exp = exp + m * (cat.mal_band[idx] * w[:, None]).sum(0)
        out[f] = (np.asarray(obs, dtype=float), np.asarray(exp, dtype=float))
        ll = np.log((out[f][0] + KAPPA_TASTE) / (out[f][1] + KAPPA_TASTE))
        for x in days_:
            idx = x["idx"]
            if f == "release":
                s = _klog(_grid["release"], ll, *x["rel"])
            elif f == "sector":
                s = ll[cat.sector_ix[idx]]
            elif f == "region":  # E within the sector already centres it
                s = ll[cat.region_ix[idx]]
            elif f == "genre":
                s = genre_reduce(cat.genres[idx].astype(float), ll)
            elif f == "length":
                s = _klog(_grid["length"], ll, np.log(cat.story_hours[idx]), np.full(len(idx), -1))
            else:
                s = cat.mal_band[idx] @ ll
            x["logW"] = x["logW"] + s
    return out


def _continuing_after(cat: Catalogue, led: Ledger, T: float) -> np.ndarray:
    """Per star, whether a next part was watchable right after `T`."""
    b = led.t <= T
    return state(cat, T, led.position[b], led.status[b]).continuation


def binge_rate(cat: Catalogue, led: Ledger) -> tuple[int, int, float]:
    """At every natural finish that left a next part watchable, did the user go straight on? The
    finishes, the times they did, and the rate under `BINGE_PRIOR`."""
    ev = led.natural
    n = k = 0
    for i, e in enumerate(ev[:-1]):
        if _continuing_after(cat, led, e.end)[e.row]:
            n += 1
            k += ev[i + 1].row == e.row
    a, b_ = BINGE_PRIOR
    return n, k, (k + a) / (n + a + b_)


def _bonuses(cat: Catalogue, led: Ledger, M: _Moment, cont: np.ndarray) -> tuple[dict[str, np.ndarray], np.ndarray, np.ndarray]:
    """The fixed bonuses' log multipliers, and per candidate the score the predicted-score bonus
    read and the favourite it sits near (-1 when none)."""
    C, n = M.C, len(M.C)
    RA, own = own_percentiles(cat, M.rated, led.rating[M.before], M.status == "dropped")
    pct = own[RA]
    predicted = np.full(n, 0.5)
    near = np.full(n, -1, dtype=np.int64)
    if len(RA):
        D = distances(cat.features[RA], cat.uncertainty[RA], cat.features[C], cat.uncertainty[C])
        D[RA[:, None] == C[None, :]] = np.inf
        k = min(KNN, len(RA))
        predicted = pct[np.argpartition(D, k - 1, axis=0)[:k]].mean(0)
        favourites = np.flatnonzero(pct >= FAVOURITE)
        if len(favourites):
            kk = min(FAVOURITE_NEIGHBOURS, n)
            nearest = np.argpartition(D[favourites], kk - 1, axis=1)[:, :kk]
            for fi, cands in zip(favourites.tolist(), nearest.tolist(), strict=True):
                for c in cands:
                    if np.isfinite(D[fi, c]) and (near[c] < 0 or D[fi, c] < D[np.searchsorted(RA, near[c]), c]):
                        near[c] = RA[fi]
    p = np.where(cont, own[C], predicted)
    med, top = float(np.median(p)), float(p.max())
    ramp = np.clip((p - med) / (top - med), 0, 1) if top > med else np.zeros(n)
    bonus = {
        "predicted_score": ramp * math.log(BONUS["predicted_score"]),
        "favourite": (near >= 0) * math.log(BONUS["favourite"]),
        "hidden_gem": cat.gem[C] * math.log(BONUS["hidden_gem"]),
    }
    return bonus, p, near


class _Now(NamedTuple):
    """The model at `now`, per candidate: what `rank` orders and explains."""
    M: _Moment
    j: int  # the runs before now
    static: dict[str, np.ndarray]  # log λ per factor
    due: dict[str, np.ndarray]  # log dueness per facet
    bonus: dict[str, np.ndarray]
    predicted: np.ndarray
    near: np.ndarray
    listed: np.ndarray
    cont: np.ndarray
    eligible: np.ndarray
    momentum_runs: np.ndarray
    entry_runs: np.ndarray
    tag_c: np.ndarray
    tags: list[str]
    genre_lam: np.ndarray
    enc: dict
    mal_since: np.ndarray  # runs since each MAL band was picked
    due_top: dict[str, tuple[np.ndarray, np.ndarray]]  # per facet, the value dominating each candidate's dueness and its runs since


def _visit(j: int, run: Run, M: _Moment, cat: Catalogue, led: Ledger, last: dict, visits: dict, in_C: bool) -> None:
    """Record what run `j` picked, for every later "runs since last picked". A taste clock ticks
    on fresh starts only, and each kind's finale clock on its own picks."""
    row, t = run.row, run.t
    fresh = not bool(M.s.continuation[row])
    if in_C:
        hours, start, finale = M.s.hours[row], M.s.start[row], M.s.finale[row]
    else:  # no candidate then: its own media's span, as `ledger` does
        own = [p for e in led.natural[run.first: run.last + 1] for p in e.media]
        hours, start, finale = run.hours, np.fmin.reduce(cat.start[own]), np.fmax.reduce(cat.finale[own])
    if fresh:
        last["genre"][cat.genres[row]] = j
        last["sector"][cat.sector_ix[row]] = j
        last["region"][cat.region_ix[row]] = j
        last["mal"][cat.mal_band[row] > 0] = j
        u, cls = _release_u(np.array([start]), t)
        visits["release"][0].append(float(u[0]))
        visits["release"][1].append(int(cls[0]))
    last["length"][_soft_classes(np.array([hours]), LENGTH_BUCKETS, LENGTH_SOFT)[0] > 0] = j
    if row in M.tag_of:  # listed then, which needs the log to be whole
        last["list"][M.tag_of[row]] = j
    last["continuation"][int(not fresh)] = j
    u, cls = _finale_u(np.array([finale]), t)
    side = visits["finale_fresh" if fresh else "finale_sequel"]
    side[0].append(float(u[0]))
    side[1].append(int(cls[0]))


def _replay(cat: Catalogue, led: Ledger, now: float) -> _Now | None:
    """Walk the user's runs in order, scoring each decision with what came before it and then
    adding its pick's O and E; return the model at `now`, None when nothing is a candidate."""
    runs = led.runs
    R = len(runs)
    run_t0 = np.array([r.t for r in runs], dtype=float)
    tags = sorted({tag or "" for *_, tag in led.listed}) or [""]
    tag_ix = {t: i for i, t in enumerate(tags)}
    nG, nB, nT = cat.genres.shape[1], cat.mal_band.shape[1], len(tags)
    nS, nR = int(cat.sector_ix.max(initial=-1)) + 1, int(cat.region_ix.max(initial=-1)) + 1
    finale_prior = _finale_prior()
    est = {
        "priority": _Tally(PRIORITY_PRIOR, KAPPA_STRUCT, R),
        "list": _Tally(np.ones(nT), KAPPA_TASTE, R),
        "entry_age": _Tally(_entry_age_prior(), KAPPA_STRUCT, R),
        "continuation": _Tally(CONTINUATION_PRIOR, KAPPA_STRUCT, R),
        "momentum": _Tally(np.ones(len(_grid["momentum"].g)), KAPPA_TASTE, R),
        "finale_fresh": _Tally(finale_prior, KAPPA_STRUCT, R),
        "finale_sequel": _Tally(finale_prior, KAPPA_STRUCT, R),
        "release": _Tally(np.ones(len(_grid["release"].g) + 1), KAPPA_TASTE, R),
        "genre": _Tally(np.ones(nG), KAPPA_TASTE, R),
        "sector": _Tally(np.ones(nS), KAPPA_TASTE, R),
        "region": _Tally(np.ones(nR), KAPPA_TASTE, R),
        "length": _Tally(np.ones(len(_grid["length"].g)), KAPPA_TASTE, R),
        "mal": _Tally(np.ones(nB), KAPPA_TASTE, R),
    }
    due = {f: _Tally(np.ones(len(_grid["dueness"].g) + 1), KAPPA_TASTE, R) for f in DUE}

    natural_pos = {p for e in led.natural for p in e.media}
    first: dict[int, float] = {}
    for p, t_ in zip(led.position.tolist(), led.t.tolist(), strict=True):
        if p not in natural_pos:
            r = int(cat.media_row[p])
            first[r] = min(first.get(r, math.inf), t_)
    imported = sorted((t_, r) for r, t_ in first.items())
    imp_t = np.array([t_ for t_, _ in imported], dtype=float)
    imp_r = np.array([r for _, r in imported], dtype=np.int64)
    levels: dict[int, dict] = {}

    def imports_at(t: float) -> tuple[dict, np.ndarray]:
        k = int(np.searchsorted(imp_t, t, side="left"))
        if k not in levels:
            levels[k] = _import_level(cat, imp_r[:k], np.floor(imp_t[:k] / DAY).astype(np.int64)) if k else {}
        return levels[k], imp_r[:k]

    watchable_after = cache(partial(_continuing_after, cat, led))

    last = {
        "genre": np.full(nG, -1), "sector": np.full(nS, -1), "region": np.full(nR, -1),
        "length": np.full(len(LENGTH_BUCKETS) + 1, -1), "mal": np.full(nB, -1), "list": np.full(nT, -1),
        "continuation": np.full(2, -1),
    }
    visits: dict[str, tuple[list, list]] = {f: ([], []) for f in ("release", "finale_fresh", "finale_sequel")}
    for j in range(R + 1):
        at_now = j == R
        t = now if at_now else runs[j].t
        M = _moment(cat, led, t, runs[j - 1].row if 0 < j < R else None, tag_ix, now=at_now)
        C, n = M.C, len(M.C)
        if at_now and not n:
            return None
        if not at_now and runs[j].row not in C:  # a pick that was no candidate: nothing to weigh
            for tally in (*est.values(), *due.values()):
                tally.record(j)
            _visit(j, runs[j], M, cat, led, last, visits, False)
            continue

        logged = t >= led.listed_from
        prio = M.priority[C].astype(np.int64)
        listed = prio > 0
        tag_c = np.array([M.tag_of.get(int(r), -1) for r in C], dtype=np.int64)
        cont = M.s.continuation[C]
        fresh = ~cont
        n_before = int(np.searchsorted(run_t0, t, side="left"))
        entry_runs = n_before - np.searchsorted(run_t0, np.where(listed, M.touched[C], t), side="left")
        last_seen = np.full(len(cat.anime_id), -math.inf)
        np.maximum.at(last_seen, cat.media_row[M.rated], led.t[M.before])
        # Momentum counts only when the next part was already watchable when the user last
        # watched the franchise: how fast the studio made it cannot be the user's momentum.
        eligible = np.zeros(n, dtype=bool)
        momentum_runs = np.zeros(n)
        for i in np.flatnonzero(cont).tolist():
            T = float(last_seen[C[i]])
            if -math.inf < T and watchable_after(T)[C[i]]:
                eligible[i] = True
                momentum_runs[i] = n_before - np.searchsorted(run_t0, T, side="right")
        finale = _finale_u(M.s.finale[C], t)
        enc: dict = {
            "priority": _onehot(prio, 4),
            "list": _onehot(np.where(listed, tag_c, -1), nT),
            "entry_age": (np.log1p(np.maximum(entry_runs, 0)).astype(float), np.full(n, -1)),
            "continuation": _onehot(cont.astype(np.int64), 2),
            "momentum": (np.log1p(np.maximum(momentum_runs, 0)), np.full(n, -1)),
            "finale_fresh": finale, "finale_sequel": finale,
            "release": _release_u(M.s.start[C], t),
            "genre": cat.genres[C].astype(float),
            "sector": _onehot(cat.sector_ix[C], nS),
            "region": _onehot(cat.region_ix[C], nR),
            "length": (np.log(np.maximum(M.s.hours[C], MIN_HOURS)), np.full(n, -1)),
            "mal": cat.mal_band[C],
        }

        # The candidates each factor reads; it is ×1 on the rest.
        scope = {
            **dict.fromkeys(FRESH_SIDE, fresh), "finale_sequel": cont, "list": listed, "entry_age": listed,
            "momentum": eligible,
        }

        level, imp_rows = imports_at(t)
        logW = np.zeros(n)
        before_f: dict[str, np.ndarray] = {}
        static: dict[str, np.ndarray] = {}
        lams: dict[str, np.ndarray] = {}
        for f in ORDER:
            before_f[f] = logW
            w = np.exp(logW - logW.max())
            if f == "site":  # fixed, every candidate, centred within each kind
                static[f] = _centre(enc["mal"] @ _SITE_LOG, w, cont.astype(np.int64))
                logW = logW + static[f]
                continue
            prior = None
            parent = scope.get(f) if isinstance(enc[f], tuple) else None
            if parent is not None and parent.any():  # a nested factor's prior shape averages ×1 over its parent
                m_b = np.exp(_klog(_grid[f], np.log(est[f].prior), *enc[f]))
                prior = est[f].prior / float((w[parent] * m_b[parent]).sum() / w[parent].sum())
            lam = est[f].lam(j, level.get(f), prior)
            lams[f] = lam
            e, ll = enc[f], np.log(lam)
            if f == "genre":
                x = genre_reduce(e, ll)
            elif isinstance(e, tuple):
                x = _klog(_grid[f], ll, *e)
            else:
                x = e @ ll
            if f in scope:
                x = np.where(scope[f], x, 0.0)
            static[f] = x
            logW = logW + x
        W_all = np.exp(logW - logW.max())
        W_sum = W_all.sum()

        # Dueness: x = runs since last picked × the user's rate for that value, under every static factor.
        seen = {f: np.zeros(len(v), dtype=bool) for f, v in last.items()}
        seen["genre"] = cat.genres[imp_rows].any(0)
        seen["sector"][cat.sector_ix[imp_rows]] = True
        seen["region"][cat.region_ix[imp_rows]] = True
        seen["length"] = _soft_classes(cat.story_hours[imp_rows], LENGTH_BUCKETS, LENGTH_SOFT).any(0)
        seen["mal"] = cat.mal_band[imp_rows].any(0)
        membership = {
            "genre": enc["genre"], "sector": enc["sector"], "region": enc["region"],
            "length": _soft_classes(M.s.hours[C], LENGTH_BUCKETS, LENGTH_SOFT), "mal": enc["mal"],
            "list": enc["list"], "continuation": enc["continuation"],
        }
        # Per facet, each (candidate, value) pair: the candidate, its weight in the value, the
        # value's log x, the value and its runs since.
        items: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = {}
        mal_since = np.zeros(nB)
        for f, Wm in membership.items():
            rate = (Wm * (W_all * scope[f] if f in scope else W_all)[:, None]).sum(0) / W_sum
            since = np.where(last[f] >= 0, j - last[f], np.where(seen[f], j + 1, 0))
            lx = np.where(since > 0, np.log(np.maximum(since * rate, 1e-300)), np.nan)
            c, v = np.nonzero(Wm)
            items[f] = (c, Wm[c, v], lx[v], v, since[v])
            if f == "mal":
                mal_since = since
        for f in ("release", "finale_fresh", "finale_sequel"):
            u, cls = enc[f]
            pu, pc = (np.array(x) for x in visits[f])
            since = np.zeros(n)
            bw = _grid[f].bw
            if len(pu):  # a visit counts within one width, or in the same class
                match = np.where((cls[:, None] < 0) & (pc[None, :] < 0), np.abs(u[:, None] - pu[None, :]) <= bw, cls[:, None] == pc[None, :])
                k_last = len(pu) - 1 - np.argmax(match[:, ::-1], axis=1)
                since = np.where(match.any(1), j - k_last, 0)
            on = cls < 0
            order = np.argsort(u[on])
            Wk = W_all * scope[f]
            us, cw = u[on][order], np.r_[0, np.cumsum(Wk[on][order])]
            mass = np.zeros(n)
            mass[on] = cw[np.searchsorted(us, u[on] + bw, side="right")] - cw[np.searchsorted(us, u[on] - bw, side="left")]
            for k in np.unique(cls[~on]).tolist():
                mass[cls == k] = Wk[cls == k].sum()
            lx = np.where(since > 0, np.log(np.maximum(since * mass / W_sum, 1e-300)), np.nan)
            items[f] = (np.arange(n), np.ones(n), lx, np.full(n, -1), since.astype(float))
        dueness: dict[str, np.ndarray] = {}
        due_top: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        for f in DUE:
            c, w_, lx, value, ago = items[f]
            logD = np.log(due[f].lam(j))
            li = np.where(np.isnan(lx), logD[-1], _grid["dueness"].at(logD[:-1], np.nan_to_num(lx)))
            num, den = np.zeros(n), np.zeros(n)
            weight = np.abs(li) if f == "genre" else w_  # genres reduce as `genre_reduce` does
            np.add.at(num, c, weight * li)
            np.add.at(den, c, weight)
            dueness[f] = np.where(den > 0, num / np.where(den > 0, den, 1), 0.0)
            if f in scope:
                dueness[f] = np.where(scope[f], dueness[f], 0.0)
            if at_now and len(c):  # per candidate, the value dominating its dueness
                o = np.lexsort((-np.abs(li) * w_, c))
                top = o[np.r_[True, c[o][1:] != c[o][:-1]]]
                val, sn = np.full(n, -1), np.full(n, -1.0)
                val[c[top]], sn[c[top]] = value[top], ago[top]
                due_top[f] = (val, sn)

        if at_now:
            bonus, predicted, near = _bonuses(cat, led, M, cont)
            return _Now(
                M, j, static, dueness, bonus, predicted, near, listed, cont, eligible, momentum_runs, entry_runs,
                tag_c, tags, lams["genre"], enc, mal_since, due_top,
            )

        # This decision's O and E, now that its estimate has been used: each factor among the
        # candidates it reads, when the pick is one of them, so a parent is never counted twice;
        # the watchlist's only while its log is whole. A region among its sector's.
        pi = int(np.flatnonzero(np.equal(C, runs[j].row))[0])
        within: dict[str, np.ndarray | None] = {}
        for f in {**est, **due}:
            mask = scope.get(f)
            reads = (mask is None or bool(mask[pi])) and (logged or CONCEPT[f] != "watchlist")
            within[f] = None if not reads else np.arange(n) if mask is None else np.flatnonzero(mask)
        if within["region"] is not None:
            sector_c = cat.sector_ix[C]
            within["region"] = np.flatnonzero(fresh & (sector_c == sector_c[pi]))
        for f, tally in est.items():
            sub = within[f]
            if sub is None:
                tally.record(j)
                continue
            w = _norm(before_f[f][sub])
            e = enc[f]
            if isinstance(e, tuple):
                u, cls = e
                extra = len(tally.prior) - len(_grid[f].g)
                tally.record(j, _kvec(_grid[f], u[[pi]], cls[[pi]], extra), _kvec(_grid[f], u[sub], cls[sub], extra, w))
            else:
                tally.record(j, e[pi], w @ e[sub])
        for f, tally in due.items():
            c, w_, lx, *_ = items[f]
            sub = within[f]
            if sub is None:
                tally.record(j)
                continue
            insub = np.zeros(n, dtype=bool)
            insub[sub] = True
            Pb = np.where(insub, W_all, 0.0)
            Pb = Pb / Pb.sum()
            sel = insub[c]
            pe, lxs = Pb[c[sel]] * w_[sel], lx[sel]
            dated = ~np.isnan(lxs)
            E = np.r_[_grid["dueness"].density(lxs[dated], pe[dated]), pe[~dated].sum()]
            mine = c == pi
            lxo, wo = lx[mine], w_[mine]
            dated = ~np.isnan(lxo)
            tally.record(j, np.r_[_grid["dueness"].density(lxo[dated], wo[dated]), wo[~dated].sum()], E)
        _visit(j, runs[j], M, cat, led, last, visits, True)
    return None  # unreachable: the loop returns at now


class Line(NamedTuple):
    """One concept's reason on a tile: its multiplier and what it names, for the frontend to
    word. `timing` is set when the concept's dueness alone passes the line floor, so a timing
    effect never reads as taste."""
    concept: str
    multiplier: float
    facts: dict[str, Any]
    timing: dict[str, Any] | None


class Tile(NamedTuple):
    anime_id: int
    rank: int
    verdict: str  # "recommended", "ranked" or "not_recommended"
    hot: bool
    heading: str | None  # the concept lifting it most, None when none does
    lines: tuple[Line, ...]


def _band(top_percent: float) -> int:
    """The hard MAL band the tile's label shows (inclusive upper edges), unscored last."""
    return len(MAL_BANDS) + 1 if math.isnan(top_percent) else bisect_left(MAL_BANDS, top_percent)


def _year(day: float) -> int:
    return (EPOCH + timedelta(days=int(day))).year


def _facts(i: int, concept: str, m: _Now, cat: Catalogue, rate: float) -> dict[str, Any]:
    """What a concept's line names for candidate `i`. Ids, not names, for what can be renamed or
    depends on the reader's title language."""
    M = m.M
    r = int(M.C[i])
    if concept == "watchlist":
        if not m.listed[i]:
            return {"priority": 0}
        tag = m.tags[m.tag_c[i]] if m.tag_c[i] >= 0 else ""
        return {"priority": int(M.priority[r]), "list": tag or None, "listed_ago": int(m.entry_runs[i])}
    if concept == "continuation":
        if not m.cont[i]:
            return {"continues": False}
        if not m.eligible[i]:
            return {"continues": True}
        k = int(m.momentum_runs[i])
        return {"continues": True, "in_import": True} if k >= m.j else {"continues": True, "last_watched_ago": k + 1}
    if concept == "finale":
        cls = int(m.enc["finale_fresh"][1][i])  # 0 airing, 1 undated
        return {"days": int(_day(M.t) - M.s.finale[r]) if cls < 0 else None, "airing": cls == 0}
    if concept == "release":
        start = M.s.start[r]
        return {"year": None if np.isnan(start) else _year(start)}
    if concept == "genre":
        ll = np.log(m.genre_lam)
        own = sorted(np.flatnonzero(cat.genres[r]).tolist(), key=lambda g: -abs(ll[g]))[:2]
        return {"genres": [cat.genre_names[g] for g in own]}
    if concept == "galaxy":
        return {"sector": int(cat.sector[r]), "region": int(cat.region[r])}
    if concept == "length":
        return {"hours": float(M.s.hours[r])}
    if concept == "mal":
        top = cat.top_percent[r]
        return {"top_percent": None if np.isnan(top) else round(float(top))}
    if concept == "predicted_score":
        return {"percentile": float(m.predicted[i]), "own": bool(m.cont[i])}
    if concept == "favourite":
        return {"anime_id": int(cat.anime_id[m.near[i]])}
    if concept == "hidden_gem":
        return {"score": float(cat.mal[r]), "votes": round(float(np.expm1(cat.votes[r])))}
    return {"rate": rate}  # next_part


def _timing(i: int, concept: str, m: _Now, cat: Catalogue) -> dict[str, Any] | None:
    """The clock of the value dominating a concept's dueness, when that dueness alone passes the
    line floor: which facet, what was picked, and how many anime ago (None: never; `in_import`:
    only in the import)."""
    facets = [f for f in DUE if CONCEPT[f] == concept]
    up, down = _FLOOR_LOG
    if not facets or down < sum(m.due[f][i] for f in facets) < up:
        return None
    f = max(facets, key=lambda f: abs(m.due[f][i]))
    r = int(m.M.C[i])
    what: dict[str, Any] = {}
    if f == "mal":
        band = _band(cat.top_percent[r])
        since = int(m.mal_since[band])
        edges = (0, *MAL_BANDS, 100)
        what["band"] = None if band > len(MAL_BANDS) else [edges[band], edges[band + 1]]
    else:
        value, since = int(m.due_top[f][0][i]), int(m.due_top[f][1][i])
        if f == "genre":
            what["genre"] = cat.genre_names[value]
        elif f == "continuation":
            what["continuation"] = value == 1
        elif f == "release":
            u, cls = m.enc["release"]
            if cls[i] != 0:  # the start years the release kernel counts: ages a with |a² − u| ≤ bw
                bw, today = BANDWIDTH["release"], _day(m.M.t)
                what["from"] = _year(today - math.sqrt(u[i] + bw) * 365.25)
                what["to"] = _year(today - math.sqrt(max(0.0, u[i] - bw)) * 365.25)
        elif f in ("finale_fresh", "finale_sequel"):
            what["state"] = ("airing", "undated")[int(m.enc[f][1][i])] if m.enc[f][1][i] >= 0 else "fresh"
    return {
        "facet": f, **what,
        "ago": since if 0 < since <= m.j else None,
        "in_import": since == m.j + 1,
    }


def _lines(i: int, logs: dict[str, float], m: _Now, cat: Catalogue, rate: float) -> tuple[Line, ...]:
    """Up to `LINES` concepts past the line floor, largest first, with at least one up and one
    down whenever there are any."""
    up, down = _FLOOR_LOG
    shown = sorted((c for c, v in logs.items() if v >= up or v <= down), key=lambda c: -abs(logs[c]))
    picked = shown[:LINES]
    for sign in (1, -1):
        side = [c for c in shown if sign * logs[c] > 0]
        if side and not any(sign * logs[c] > 0 for c in picked):
            picked[-1] = side[0]
    picked.sort(key=lambda c: -abs(logs[c]))
    return tuple(
        Line(c, math.exp(logs[c]), _facts(i, c, m, cat, rate), _timing(i, c, m, cat))
        for c in picked
    )


def rank(cat: Catalogue, led: Ledger, now: float, *, hot: bool = True) -> list[Tile]:
    """The user's whole ranking at `now`: every candidate with its verdict and its reasons. With
    `hot` on, all of them by score; off, the anime that aren't hot by score, then the hot ones."""
    m = _replay(cat, led, now)
    if m is None:
        return []
    n = len(m.M.C)
    conc = {c: np.zeros(n) for c in CONCEPTS}
    for parts in (m.static, m.due):
        for f, v in parts.items():
            conc[CONCEPT[f]] += v
    for c, v in m.bonus.items():
        conc[c] += v
    total = np.sum(list(conc.values()), axis=0)
    rate = binge_rate(cat, led)[2]

    # The run in progress: its next part's score is set so its chance of being next is the
    # user's binge rate. It is judged apart, since its fixed chance would deflate every other.
    binge = None
    if led.natural and n > 1:
        hit = np.flatnonzero(led.natural[-1].row == m.M.C)
        if len(hit) and m.cont[hit[0]]:
            binge = int(hit[0])
            others = np.delete(total, binge)
            top = others.max()
            score = top + math.log(rate * np.exp(others - top).sum() / (1 - rate))
            conc["next_part"][binge] = score - total[binge]
            total[binge] = score

    # A concept the same on every candidate explains no tile over another.
    shown = [c for c in CONCEPTS if np.ptp(conc[c]) != 0]
    rest = np.delete(np.arange(n), binge) if binge is not None else np.arange(n)
    p = np.zeros(n)
    p[rest] = _norm(total[rest])
    lifted = np.any([conc[c] >= _FLOOR_LOG[0] for c in shown], axis=0)
    chance = 1 / len(rest)
    verdict = np.where(
        (p > chance) & lifted, "recommended", np.where(p < chance / NOT_RECOMMENDED, "not_recommended", "ranked"),
    ).astype(object)
    if binge is not None:
        verdict[binge] = "recommended"

    is_hot = m.M.verdict == "hot"
    by_score = np.argsort(-total, kind="stable")
    order = by_score if hot else np.r_[by_score[~is_hot[by_score]], by_score[is_hot[by_score]]]
    tiles = []
    for position, i in enumerate(order.tolist(), start=1):
        logs = {c: float(conc[c][i]) for c in shown}
        lifting = [c for c in shown if logs[c] > 0]
        tiles.append(Tile(
            anime_id=int(cat.anime_id[m.M.C[i]]), rank=position, verdict=str(verdict[i]), hot=bool(is_hot[i]),
            heading=max(lifting, key=logs.__getitem__) if lifting else None,
            lines=_lines(i, logs, m, cat, rate),
        ))
    return tiles
