"""The recommender's numerics: a user's natural history, the candidates and what picking one
commits to, and the ranking over them (`rank`), as docs/features/recommender.md describes.

Like `galaxy_compute`, whose `distances` it compares stars with, it imports nothing else
from the app: the rows arrive with the app's own definitions resolved
(`recommender_service.load_catalogue`, `load_ledger`), so it can replay any past moment.
"""

import hashlib
import io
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
# A media's hours when MAL leaves a count out: the catalogue's median for its type.
MEDIAN_EPISODES = {"TV": 13, "ONA": 12, "Movie": 1, "Special": 1, "OVA": 1, "TVSpecial": 1}
MEDIAN_DURATION = {"TV": 1420, "Movie": 5160, "ONA": 641, "Special": 660, "OVA": 1500, "TVSpecial": 1441}

VERSION = 13
EPOCH = date(1970, 1, 1)
DAY = 86400.0


def version() -> str:
    """What a ranking is computed with: `VERSION` and every module constant."""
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
    premiere_day: date | None  # `Media.premiere_day`
    aired_to: date | None
    finished_on: date | None  # `search_filters.FINISHED_ON`
    finished_in: int | None  # `search_filters.FINISHED_IN`
    unaired: bool  # airing_status is "Not yet aired"
    airing: bool  # airing_status is "Currently Airing"
    awaited: bool  # in `search_filters.AWAITED_STORY`


class StarRow(NamedTuple):
    anime_id: int
    features: list[float]
    uncertainty: float
    sector: int
    region: int
    score: float | None  # the anime's MAL score and votes, as the app shows them
    votes: float | None
    genres: tuple[str, ...]  # its majority genres and themes
    top_percent: float | None = None  # the "Top N%" badge, None when unscored


class RatingRow(NamedTuple):
    media_id: int
    rating: float
    episodes_watched: int | None
    # Its watch-status log in order, (epoch seconds, `WatchStatus` value, episodes then): never
    # empty, since a rating's first status is logged with it.
    log: tuple[tuple[float, str, int | None], ...]

    @property
    def start(self) -> float:
        """When it was rated: its first status."""
        return self.log[0][0]


class ListingRow(NamedTuple):
    """One stretch of a watchlist entry at one priority and on one list. A live entry runs from
    its last change to now (`until` None); history rebuilt from the dumps splits an entry at each
    change and ends it where it left the list."""
    media_id: int
    priority: int
    since: float  # listed, or last changed
    until: float | None
    tag: int | None = None  # the list's id
    age_from: float | None = None  # where its entry age starts (`listings_from_log`); None for `since`


def listings_from_log(events: list[tuple[int, str, int, int | None, float]]) -> list[ListingRow]:
    """Each entry's stretches from the watchlist's log, `(media_id, kind, priority, tag, at)` in
    order: an add or a change opens one, closing the one before, and a removal closes it. Each
    carries where its entry age starts: docs/features/recommender.md, "The ranking", watchlist."""
    current: dict[int, ListingRow] = {}
    out = []
    for media_id, kind, priority, tag, at in events:
        before = current.pop(media_id, None)
        if before is not None:
            out.append(before._replace(until=at))
        if kind != "removed":
            age_from: float | None = at
            if kind == "changed" and before is not None and priority >= before.priority:  # 1 is high
                age_from = before.age_from
            current[media_id] = ListingRow(media_id, priority, at, None, tag, age_from)
    out.extend(current.values())
    return out


# --- Time ---------------------------------------------------------------------------------------

def _day(t: float) -> int:
    return math.floor(t / DAY)


def _start_day(m: MediaRow) -> float:
    """The day a media's season starts, else its `premiere_day`, else NaN."""
    if m.season_key:
        year, rank = divmod(m.season_key, 10)
        return float((date(year, 3 * rank - 2, 1) - EPOCH).days)
    return float((m.premiere_day - EPOCH).days) if m.premiere_day else math.nan


def _finale_day(m: MediaRow) -> float:
    """The day a media's last episode airs: MAL's end date, past or ahead; for an airing season
    without one, inf (why: docs/features/recommender.md, "The ranking"); else the day it aired, NaN
    where MAL gives only a year."""
    if m.airing and not m.aired_to:
        return math.inf
    return float((m.finished_on - EPOCH).days) if m.finished_on else math.nan


# --- The catalogue -------------------------------------------------------------------------------

class Catalogue(NamedTuple):
    """Every star with the facts the ranking reads, and every media of a starred anime in
    (anime, chronological) order. Built from the DAO's rows and shared read-only across recomputes
    (`recommender_service.load_catalogue`)."""
    anime_id: np.ndarray
    row_of: dict[int, int]
    features: np.ndarray
    uncertainty: np.ndarray
    sector: np.ndarray
    region: np.ndarray
    mal: np.ndarray  # NaN when unscored
    votes: np.ndarray
    genres: np.ndarray  # (anime, genre) bool
    position_of: dict[int, int]  # in position order
    media_row: np.ndarray
    main: np.ndarray
    hours: np.ndarray  # imputed where MAL leaves a count out
    raw_episodes: np.ndarray  # NaN when unknown
    raw_duration: np.ndarray
    standalone: np.ndarray
    start: np.ndarray  # day, NaN when unknown
    finale: np.ndarray  # day its last episode airs, inf while airing without MAL's end date
    finale_year: np.ndarray  # the first day of the year it ended in where MAL gives no more, else -inf
    aired_day: np.ndarray  # the day it counts as aired from: -inf when undated, inf when not aired yet
    ready: list["ReadyItem"]  # each media's readiness facts, its watch status left to the user
    awaited_of: list[list[int]]  # per star, the positions of its awaited story's media
    genre_names: list[str]  # the `genres` columns
    top_percent: np.ndarray  # per star, NaN when unscored
    mal_band: np.ndarray  # (star, band) soft membership in `MAL_BANDS`' bands, the last one unscored
    gem: np.ndarray  # per star: the Hidden gems carousel's rule holds
    sector_ix: np.ndarray  # per star, its sector and region as 0-based indices
    region_ix: np.ndarray
    story_hours: np.ndarray  # per star, its aired main story's hours and earliest start, as an
    story_start: np.ndarray  # import's anime is weighed when its whole story was the commitment
    first_aired: np.ndarray  # per star, the day its main story first aired
    waits: np.ndarray  # per star, whether its awaited story waits for someone who touched none of it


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
    genres = np.zeros((n, len(genre_col)), dtype=bool)
    for r, s in enumerate(stars):
        genres[r, [genre_col[g] for g in s.genres]] = True
    mal = np.array([math.nan if s.score is None else s.score for s in stars], dtype=float)
    awaited_of: list[list[int]] = [[] for _ in range(n)]
    for p, m in enumerate(media):
        if m.awaited:
            awaited_of[rows[p]].append(p)
    top = np.array([s.top_percent for s in stars], dtype=float)
    band = np.zeros((n, len(MAL_BANDS) + 2))
    band[~np.isnan(top), :-1] = _soft_classes(top[~np.isnan(top)], MAL_BANDS, MAL_SOFT)
    band[np.isnan(top), -1] = 1
    votes = np.array([s.votes or 0.0 for s in stars], dtype=float)
    gem = np.zeros(n, dtype=bool)
    if hidden_gem:
        gem = ((mal >= hidden_gem["score_min"])
               & (votes >= hidden_gem["scored_by_min"]) & (votes <= hidden_gem["scored_by_max"]))
    # MAL's status over its date: a premiere can slip, and a partial date is padded early
    # (docs/features/scraping.md).
    aired_day = np.array([
        math.inf if m.unaired else float((m.premiere_day - EPOCH).days) if m.premiere_day else -math.inf for m in media
    ])
    first_aired = np.full(n, np.inf)
    np.minimum.at(first_aired, rows[main], aired_day[main])
    sector = np.array([s.sector for s in stars], dtype=np.int64)
    region = np.array([s.region for s in stars], dtype=np.int64)
    ready = [
        ReadyItem(m.main, "airing" if m.airing else "unaired" if m.unaired else "aired", m.season_key, None, m.total_watch_time)
        for m in media
    ]
    cat = Catalogue(
        anime_id=np.array([s.anime_id for s in stars], dtype=np.int64), row_of=row_of,
        features=np.array([s.features for s in stars], dtype=np.float64) if n else np.zeros((0, 0)),
        uncertainty=np.array([s.uncertainty for s in stars], dtype=np.float64),
        sector=sector, region=region,
        mal=mal, votes=votes, genres=genres,
        position_of={m.media_id: i for i, m in enumerate(media)},
        media_row=rows, main=main, hours=hours,
        raw_episodes=np.array([m.episodes or math.nan for m in media], dtype=float),
        raw_duration=np.array([m.duration_seconds or math.nan for m in media], dtype=float),
        standalone=np.array([(m.total_watch_time or 0) >= STANDALONE_SECONDS for m in media], dtype=bool),
        start=np.array([_start_day(m) for m in media]),
        finale=np.array([_finale_day(m) for m in media]),
        finale_year=np.array([
            float((date(m.finished_in, 1, 1) - EPOCH).days) if m.finished_in else -math.inf for m in media
        ]),
        aired_day=aired_day,
        ready=ready,
        awaited_of=awaited_of, genre_names=list(genre_col),
        top_percent=top, mal_band=band, gem=gem,
        sector_ix=np.unique(sector, return_inverse=True)[1], region_ix=np.unique(region, return_inverse=True)[1],
        story_hours=np.zeros(n), story_start=np.zeros(n), first_aired=first_aired,
        # Any season's answer: with no watch status, soon, later and tba media all wait alike.
        waits=np.array([not something_to_watch([ready[p] for p in ps], 0) for ps in awaited_of], dtype=bool),
    )
    hours_, start_, _ = _commitment(cat, cat.main & (cat.aired_day < np.inf), n)
    cat = cat._replace(story_hours=np.maximum(hours_, MIN_HOURS), story_start=start_)
    # Read-only: one catalogue serves every user's ranking (`recommender_service.load_catalogue`).
    for field in cat:
        if isinstance(field, np.ndarray):
            field.flags.writeable = False
    return cat


# --- A user's history --------------------------------------------------------------------------

class Event(NamedTuple):
    """A natural anime event: one anime's media started or finished on one day (`media_events`)."""
    t: float
    row: int
    hours: float
    media: tuple[int, ...]  # catalogue positions
    end: float  # its last media's time
    kind: str = ""  # its media's one kind of event (`media_events`), "" when they differ


class Run(NamedTuple):
    """Consecutive natural events of one anime, whatever the days between: one pick, its
    watch time summed. The pick clock ticks per run, and every decision starts one."""
    row: int
    t: float
    hours: float
    first: int  # its first and last event in `Ledger.natural`
    last: int
    kind: str = ""  # its events' one kind, "" when they differ


class Listed(NamedTuple):
    """A `ListingRow` as `Ledger.listed` holds it: at its media's catalogue position, an open one
    until inf, and its entry age's start filled in."""
    position: int
    priority: int
    since: float
    until: float
    tag: int | None
    age_from: float


class Ledger(NamedTuple):
    """One user's history, prepared once: every rated media with its start and its statuses over
    time, the natural events in order and their runs, the watchlist's stretches and the franchise
    signals the readiness verdict reads."""
    position: np.ndarray  # catalogue position of each rated media
    t: np.ndarray  # its start: its first status
    rating: np.ndarray
    # Every status a rated media reached, its rewatches included, in time order: the index of
    # the media in `position`, when, and the `WatchStatus` value.
    log_media: np.ndarray
    log_t: np.ndarray
    log_status: np.ndarray
    natural: list[Event]
    runs: list[Run]
    start: int | None  # the first natural day
    listed: list[Listed]
    listed_from: float  # when `listed` starts to hold the whole history, inf when it never does
    franchise: dict[int, tuple[bool, int | None]]  # per star: `franchise_signals`


def media_events(ratings: list[RatingRow], episodes: np.ndarray, duration: np.ndarray) -> tuple[np.ndarray, ...]:
    """The rated media's events in time order, as (rating index, time, hours, kind: "start",
    "finish" or "rewatch"), their hours from `watch_hours` over each rating's media `episodes` and
    `duration`: docs/features/recommender.md, "The natural history", gives the rule."""
    total = watch_hours(
        np.array([np.nan if r.episodes_watched is None else r.episodes_watched for r in ratings], dtype=float),
        episodes, duration,
    ).tolist()
    # Where each log first reads completed: at 0 it was completed when rated, with no start apart.
    completed = [next((j for j, (_, status, _) in enumerate(r.log) if status == "completed"), None) for r in ratings]
    # The episodes logged before a later first completion, none when unknown: never the media's whole count.
    logged = np.array([(r.log[c - 1][2] or 0) if c else 0 for r, c in zip(ratings, completed, strict=True)], dtype=float)
    before = np.minimum(watch_hours(logged, episodes, duration), total).tolist()
    rows: list[tuple[float, int, float, str]] = []
    for i, (r, c) in enumerate(zip(ratings, completed, strict=True)):
        if c:
            rows += [(r.start, i, before[i], "start"), (r.log[c][0], i, total[i] - before[i], "finish")]
        else:
            rows.append((r.start, i, total[i], "start"))
        if c is not None:
            rows += [(at, i, total[i], "rewatch") for at, _, _ in r.log[c + 1:]]
    rows.sort()
    return (
        np.array([i for _, i, _, _ in rows], dtype=np.int64), np.array([t for t, *_ in rows], dtype=float),
        np.array([h for _, _, h, _ in rows], dtype=float), np.array([k for *_, k in rows], dtype=str),
    )


def _as_of(led: Ledger, t: float, *, inclusive: bool = False) -> tuple[np.ndarray, ...]:
    """The media rated before `t` (by it, `inclusive`), each with its status then: their indices in
    `led.position`, ascending, and their positions, statuses and the times those were logged."""
    k = int(np.searchsorted(led.log_t, t, side="right" if inclusive else "left"))
    media, back = np.unique(led.log_media[:k][::-1], return_index=True)  # each one's latest: its last in time order
    latest = k - 1 - back
    return media, led.position[media], led.log_status[latest], led.log_t[latest]


def natural_days(days: dict[int, tuple[float, int]], override: int | None) -> tuple[set[int], int | None]:
    """Which of the days with events (day → (hours, distinct anime)) are natural, and the first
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


def natural_events(
    t: np.ndarray, hours: np.ndarray, anime: list[int], override: float | None,
) -> tuple[np.ndarray, int | None]:
    """Which events (`media_events`) are in the user's own order, and its first day: `natural_days`
    over each day's watch time and distinct anime. `override` is the start of the rating the user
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
    """`override` is the chosen rating's start (`natural_events`). `franchise` maps anime
    ids to `franchise_signals`; a past moment reads them as they stand today. `listed_from` is
    when `listings` start to hold the whole watchlist history: before it, or with no such
    history, the list reads as empty."""
    rated = [r for r in ratings if r.media_id in cat.position_of]
    position = np.array([cat.position_of[r.media_id] for r in rated], dtype=np.int64)
    of, t, hours, kind = media_events(rated, cat.raw_episodes[position], cat.raw_duration[position])
    row_of = cat.media_row[position[of]].tolist()
    day_of = np.floor(t / DAY).astype(np.int64).tolist()
    keep, start = natural_events(t, hours, row_of, override)
    grouped: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i in np.flatnonzero(keep).tolist():
        grouped[(row_of[i], day_of[i])].append(i)
    events = sorted(
        Event(t=float(t[ix].min()), row=row, hours=float(hours[ix].sum()),
              media=tuple(dict.fromkeys(position[of[ix]].tolist())), end=float(t[ix].max()),
              kind=one.pop() if len(one := set(kind[ix].tolist())) == 1 else "")
        for (row, _), ix in grouped.items()
    )
    # The log's own order breaks a tie: two statuses written in one transaction share its time.
    log = sorted((at, i, j, status) for i, r in enumerate(rated) for j, (at, status, _) in enumerate(r.log))
    listed = [
        Listed(cat.position_of[x.media_id], x.priority, x.since, math.inf if x.until is None else x.until,
               x.tag, x.since if x.age_from is None else x.age_from)
        for x in listings if x.media_id in cat.position_of
    ]
    runs: list[Run] = []
    for i, e in enumerate(events):
        if runs and runs[-1].row == e.row:
            runs[-1] = runs[-1]._replace(
                hours=runs[-1].hours + e.hours, last=i, kind=runs[-1].kind if runs[-1].kind == e.kind else "",
            )
        else:
            runs.append(Run(e.row, e.t, e.hours, i, i, e.kind))
    return Ledger(
        position=position, t=np.array([r.start for r in rated], dtype=float),
        rating=np.array([r.rating for r in rated], dtype=float),
        log_media=np.array([i for _, i, _, _ in log], dtype=np.int64), log_t=np.array([at for at, *_ in log], dtype=float),
        log_status=np.array([status for *_, status in log], dtype="U9"),
        natural=events, runs=runs, start=start, listed=listed, listed_from=listed_from,
        franchise={cat.row_of[a]: v for a, v in (franchise or {}).items() if a in cat.row_of},
    )


def _active(listed: list[Listed], listed_from: float, t: float) -> list[Listed]:
    """The stretches on the list at `t`: none before `listed_from`, docs/features/recommender.md,
    "The watchlist's history"."""
    if t < listed_from:
        return []
    return [x for x in listed if x.since <= t < x.until]


def listing(
    cat: Catalogue, led: Ledger, t: float,
) -> tuple[list[Listed], np.ndarray, np.ndarray, dict[int, int | None]]:
    """The watchlist at `t`: its stretches then active, as `Ledger.listed` holds them, and per star
    its best entry's priority (0 when unlisted), where that entry's age starts and, when listed, its
    list, all one entry's so a line never names one's priority beside another's age:
    docs/features/recommender.md, "The ranking", watchlist."""
    active = _active(led.listed, led.listed_from, t)
    priority = np.zeros(len(cat.anime_id), dtype=np.int64)
    age_from = np.full(len(cat.anime_id), -math.inf)
    tag_of: dict[int, int | None] = {}
    for x in sorted(active, key=lambda x: (-x.priority, x.since)):  # each star's best last
        r = int(cat.media_row[x.position])
        priority[r], age_from[r], tag_of[r] = x.priority, x.age_from, x.tag
    return active, priority, age_from, tag_of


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


# Why an anime reads hot, in the order every list of them takes.
HOT_REASONS = ("airing", "soon")


class Blockers(NamedTuple):
    """What holds a selection hot (`_hold`)."""
    soon: bool  # an entry due next season or earlier
    airing: tuple[int, ...]  # the selection's airing items that hold it, as indices into it
    franchise: bool  # the franchise's airing main story holds it

    @property
    def reasons(self) -> tuple[str, ...]:
        return tuple(r for r, on in zip(HOT_REASONS, (bool(self.airing) or self.franchise, self.soon), strict=True) if on)


def _hold(
    items: list[ReadyItem], franchise_airing: bool, franchise_upcoming_key: int | None, next_key: int,
) -> tuple[Blockers | None, bool]:
    """Tests B1 and B2 and the standalone rule: what holds the selection hot, None when nothing
    does, and whether it is standalone. `readiness` reads the verdict off it, the hot levels
    the blockers."""
    classes = [media_class(i, next_key) for i in items]
    governing = [k for k, i in enumerate(items) if i.main] or list(range(len(items)))
    pending = [k for k in governing if classes[k] in ("airing", "soon")]
    upcoming = franchise_upcoming_key is not None and franchise_upcoming_key <= next_key
    franchise_blocks = franchise_airing or upcoming
    standalone = franchise_blocks and any((i.total_watch_time or 0) >= STANDALONE_SECONDS for i in items)
    by_franchise = franchise_blocks and not standalone
    if not pending and not by_franchise:
        return None, standalone
    soon = any(classes[k] == "soon" for k in pending) or (by_franchise and upcoming)
    airing = tuple(k for k in pending if classes[k] == "airing")
    return Blockers(soon, airing, by_franchise and franchise_airing), standalone


def _judge(
    items: list[ReadyItem], franchise_airing: bool, franchise_upcoming_key: int | None, next_key: int,
) -> tuple[str, Blockers | None]:
    """The readiness verdict and, when hot, what holds it: `readiness` reads it for the shared case
    table and `_verdicts` for the recommender, so the recommender's verdicts are the ones that table
    checks."""
    blockers, standalone = _hold(items, franchise_airing, franchise_upcoming_key, next_key)
    if blockers is not None:
        return "hot", blockers
    if not something_to_watch(items, next_key):
        return "waiting", None
    return ("standalone" if standalone else "ready"), None


def readiness(items: list[ReadyItem], franchise_airing: bool, franchise_upcoming_key: int | None, next_key: int) -> str:
    """ready, standalone, hot or waiting: tests A, B1 and B2 and the standalone rule."""
    return _judge(items, franchise_airing, franchise_upcoming_key, next_key)[0]


def _verdicts(
    cat: Catalogue, C: np.ndarray, led: Ledger, listed: np.ndarray, s: "State", status_of: dict[int, str], t: float,
    *, full: bool = True,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Each candidate's verdict, as docs/features/recommender.md, "Candidates", gives it, and for
    a hot one its reasons (`HOT_REASONS`) and the latest finale of what airs among its blockers
    (which media: "The hot tier" there), inf if one is undated or none airs. Without `full`, only
    whether it is waiting ("" otherwise), and no reasons or finales: all a past moment's candidates
    need. One with nothing listed and not continuing is, by the candidate rule, one nobody touched,
    and reads its answer off `Catalogue.waits`."""
    selection: dict[int, list[int]] = defaultdict(list)
    for p in listed.tolist():
        selection[int(cat.media_row[p])].append(p)
    next_key = next_season_key(t)
    out = np.full(len(C), "", dtype="U10")
    judged_whole = len(C) if full else 0
    hot = np.empty(judged_whole, dtype=object)
    hot.fill(())  # np.full reads a tuple as an array to broadcast
    finale = np.full(judged_whole, math.inf)
    judged = np.ones(len(C), dtype=bool)
    if not full:
        untouched = ~s.continuation[C] & ~np.isin(C, list(selection))
        out[untouched & cat.waits[C]] = "waiting"
        judged = ~untouched
    for i in np.flatnonzero(judged).tolist():
        r = int(C[i])
        if s.planned[r]:
            ps = selection[r]
        elif r in selection:  # nothing listed has aired: the awaited story, and a remake the user lists
            ps = list({*cat.awaited_of[r], *(p for p in selection[r] if cat.main[p])})
        else:
            ps = cat.awaited_of[r]
        items = [cat.ready[p]._replace(watch_status=status_of[p]) if p in status_of else cat.ready[p] for p in ps]
        if not something_to_watch(items, next_key):
            out[i] = "waiting"
            continue
        if not full:
            continue
        out[i], blockers = _judge(items, *led.franchise.get(r, (False, None)), next_key)
        if blockers is None:
            continue
        hot[i] = blockers.reasons
        airs = [ps[k] for k in blockers.airing]
        if blockers.franchise:  # the media `watchlist_dao.franchise_signals` reads as the franchise airing
            airs += [p for p in cat.awaited_of[r] if cat.ready[p].phase == "airing" and status_of.get(p) != "dropped"]
        if airs:
            finale[i] = float(np.max(cat.finale[airs]))
    return out, hot, finale


# --- What can be picked at a moment ---------------------------------------------------------------

class State(NamedTuple):
    candidate: np.ndarray  # per star
    continuation: np.ndarray
    planned: np.ndarray  # some listed media has aired: the list, not the main story, is the commitment
    hours: np.ndarray  # what picking it commits to
    start: np.ndarray  # the day that commitment's earliest season starts, NaN when unknown
    finale: np.ndarray  # the day its last season ends, NaN when undated, inf as in `Catalogue.finale`


def state(
    cat: Catalogue, t: float, rated: np.ndarray, status: np.ndarray, listed: np.ndarray | None = None,
) -> State:
    """Each star's standing at `t`, from the media rated before it (`rated`, catalogue
    positions, with each one's `status`) and the media listed at it. Who is a candidate:
    docs/features/recommender.md, "Candidates"."""
    n = len(cat.anime_id)
    aired, unwatched, touched, has_main, continuation = _standing(cat, _day(t), rated, status, 0, n)
    candidate = (has_main & ~touched) | continuation
    commit = unwatched
    planned = np.zeros(n, dtype=bool)
    if listed is not None:
        on_list = np.zeros(len(cat.media_row), dtype=bool)
        on_list[listed] = True
        on_list &= aired
        planned = np.bincount(cat.media_row[on_list], minlength=n) > 0
        candidate = candidate | (planned & has_main)
        commit = np.where(planned[cat.media_row], on_list, unwatched)
    return State(candidate, continuation, planned, *_commitment(cat, commit, n))


def _standing(
    cat: Catalogue, day: int, rated: np.ndarray, status: np.ndarray, first: int, n: int,
) -> tuple[np.ndarray, ...]:
    """What the candidate rule reads off the media, over the stars `first` to `first + n` alone, so
    a one-star answer reads the same rule as the whole catalogue's: per media of those stars, aired
    by `day` and, of the aired main story, not completed; per star, touched, with an aired main
    media, and continuing. Media sort by star, so the stars' media are one slice."""
    lo, hi = np.searchsorted(cat.media_row, [first, first + n])
    rows, main = cat.media_row[lo:hi] - first, cat.main[lo:hi]
    aired = cat.aired_day[lo:hi] <= day
    aired_main = main & aired

    def flag(positions: np.ndarray) -> np.ndarray:
        mask = np.zeros(hi - lo, dtype=bool)
        mask[positions[(positions >= lo) & (positions < hi)] - lo] = True
        return mask

    def per_star(mask: np.ndarray) -> np.ndarray:
        return np.bincount(rows[mask], minlength=n)

    unwatched = aired_main & ~flag(rated[status == "completed"])
    touched = per_star(flag(rated)) > 0
    has_main = per_star(aired_main) > 0
    dropped_main = per_star(main & flag(rated[status == "dropped"])) > 0
    return aired, unwatched, touched, has_main, touched & ~dropped_main & (per_star(unwatched) > 0)


def _last_finale(cat: Catalogue, star: np.ndarray, positions: np.ndarray, n: int) -> np.ndarray:
    """Per star, the last finale among its `positions` (`star` names each one's), NaN without one
    and where a part ended in a later year, on a day MAL doesn't give (`search_filters.FINISHED_IN`)."""
    last, year = np.full(n, math.nan), np.full(n, -math.inf)
    np.fmax.at(last, star, cat.finale[positions])
    np.maximum.at(year, star, cat.finale_year[positions])
    last[year > last] = math.nan
    return last


def _commitment(cat: Catalogue, mask: np.ndarray, n: int) -> tuple[np.ndarray, ...]:
    """Per star, the hours, earliest start and last finale of the media picking it starts:
    walking its masked media in order, everything up to the first standalone media, or that
    media alone when it comes first."""
    idx = np.flatnonzero(mask)
    hours = np.zeros(n)
    if not len(idx):
        return hours, np.full(n, math.nan), np.full(n, math.nan)
    rows = cat.media_row[idx]
    alone = cat.standalone[idx]
    first = np.r_[True, rows[1:] != rows[:-1]]
    seen = np.cumsum(alone)
    before_group = np.maximum.accumulate(np.where(first, seen - alone, 0))
    opens_alone = alone[first][np.cumsum(first) - 1]
    take = first | (~opens_alone & (seen - before_group == 0))
    star, taken = rows[take], idx[take]
    np.add.at(hours, star, cat.hours[taken])
    start = np.full(n, math.nan)
    np.fmin.at(start, star, cat.start[taken])
    return hours, start, _last_finale(cat, star, taken, n)


def _rank(x: np.ndarray) -> np.ndarray:
    """1-based ranks, ties averaged — `scipy.stats.rankdata`'s default, kept here because
    importing `scipy.stats` costs ~0.5 s on the first request a process serves."""
    _, inverse, counts = np.unique(x, return_inverse=True, return_counts=True)
    ends = np.cumsum(counts)
    return (ends - (counts - 1) / 2)[inverse]


# --- The ranking -------------------------------------------------------------------------------------
# `rank` is the entry point. What the estimator and each constant below mean:
# docs/features/recommender.md, "The ranking"; why each is set where it is:
# compound-docs/2026-11-12-v0.16.6-recommender-study.md, "Constants".

KAPPA_TASTE = 2.0  # κ for a factor whose prior is flat (×1)
KAPPA_STRUCT = 1.0  # κ for a factor with a population prior: the user's own picks take over sooner
PRIORITY_PRIOR = (0.5, 20.0, 6.0, 2.0)  # unlisted, high, medium, low
CONTINUATION_PRIOR = (1.0, 3.0)  # fresh start, continuation
FINALE_PRIOR = ((30, 4.0), (90, 2.0), (365, 1.0), (math.inf, 0.7))  # days since the finale → lift
ENTRY_AGE_PRIOR = ((1, 10.0), (30, 2.0))  # runs since listed → lift, log-linear between
BINGE_PRIOR = (3.0, 2.0)  # Beta(went straight on, did not)
MIN_HOURS = 0.05  # a length's floor, so its log stays finite
# The Top N% bands, and the fixed lift each gives every candidate (unscored last): a new or light
# user gets "new but not bad" until their own MAL residual takes over.
MAL_BANDS = (5, 10, 20, 35, 50, 75, 85)
SITE_RANK = (3.0, 2.2, 1.6, 1.2, 1.0, 1.0, 0.6, 1 / 3, 1 / 5)
MAL_SOFT = 2.5  # Top N% points each band edge ramps over, either side
# Hours: the length dueness's buckets — a film or short, one cour, two cours, a long series — each
# edge in a gap between the lengths shows pile up at, so no edge splits one kind of show.
LENGTH_BUCKETS = (3.0, 7.5, 14.0)
LENGTH_SOFT = 1.0  # hours each bucket edge ramps over, either side
# Kernel widths, each about one step a person would notice: finale on log(days + 8), release on
# years² (recent years blur into one era, the past spreads out), length on log hours, entry age
# and momentum on log(1 + runs), dueness on log(runs since × rate).
BANDWIDTH = {"finale": 0.5, "release": 40.0, "length": 0.35, "entry_age": 0.5, "momentum": 0.5, "dueness": 0.4}
AIRING_AHEAD = 7  # days: a finale further ahead is airing, off the finale clock (`_dated`)
# Recency weights: runs within `RECENT_RUNS[0]` of the decision, then up to `RECENT_RUNS[1]`, then
# older runs with the import.
RECENT_RUNS = (10, 50)
RECENCY = (1.0, 0.5, 0.25)
BONUS = {"predicted_score": 1.5, "favourite": 1.3, "hidden_gem": 1.4}
KNN = 20  # the rated anime nearest a candidate whose own percentiles predict its score
FAVOURITE = 0.9  # own percentile at or above which a rated anime is a favourite (top 10%)
FAVOURITE_NEIGHBOURS = 10  # the candidates nearest each favourite that read as near it
LINE_FLOOR = (1.2, 0.83)  # a concept between these multipliers is no reason
LINES = 5
NOT_RECOMMENDED = 10  # this many times less likely than a random candidate

ORDER = (
    "priority", "list", "entry_age", "continuation", "momentum", "finale_fresh", "finale_sequel",
    "release", "genre", "sector", "region", "length", "site", "mal",
)
TASTE = ("release", "genre", "sector", "region", "length", "mal")  # counted in the import too
# Fresh starts only, reading ×1 on a continuation: taste, since a continuation's kind was decided
# when its first part started, and the fresh finale curve, whose counterpart is the sequel's.
FRESH_SIDE = frozenset({"release", "genre", "sector", "region", "mal", "finale_fresh"})
DUE = ("genre", "sector", "region", "length", "list", "mal", "release", "finale_fresh", "finale_sequel", "continuation")
# Each concept, in order, with the kind of reason it is: the tile's dot colours by its family,
# and `_heading` reads it. Continuing a franchise rather than starting a fresh one is a preference,
# so taste; going straight on to the next part is a matter of when, so timing.
FAMILY = {
    "watchlist": "list", "continuation": "taste", "finale": "timing", "release": "timing", "genre": "taste",
    "galaxy": "taste", "length": "length", "mal": "quality", "predicted_score": "quality", "favourite": "taste",
    "hidden_gem": "quality", "next_part": "timing",
}
CONCEPTS = tuple(FAMILY)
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
# grid's repr names its address. The finale grid starts at least a kernel's reach (`_Grid`'s
# taps, four widths) below finale day (log 8), the lowest value, so a finale-day pick's whole
# kernel stays on it: a wider finale bandwidth needs a lower start.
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


def genre_reduce(G: np.ndarray, loglam: np.ndarray) -> np.ndarray:
    """A candidate's genres as one log λ: their mean weighted by |log λ|, so a neutral genre is
    silent — BL ×10, Comedy ×1, Romance ×2 read ×6.9."""
    L = G * loglam[None, :]
    den = np.abs(L).sum(1)
    return np.where(den > 0, (np.abs(L) * L).sum(1) / np.where(den > 0, den, 1), 0.0)


# The clocks: NaN off them, which every reader skips — a value there is no reason either way.
def _release_u(start: np.ndarray | float, t: float) -> np.ndarray | float:
    """Years since a release start, squared; NaN when undated."""
    return np.maximum((_day(t) - start) / 365.25, 0) ** 2


def _finale_u(finale: np.ndarray | float, t: float) -> np.ndarray:
    """log(days since the finale + 8), a finale still ahead reading as finale day (why:
    docs/features/recommender.md, "The ranking"); NaN off the clock (`_dated`). `_finale_fade`
    weighs the days before it as they are read."""
    return np.where(_dated(finale, t), np.log(np.maximum(_day(t) - finale, 0) + 8), np.nan)


def _finale_fade(ahead: np.ndarray) -> np.ndarray:
    """The share of the finale-day lift a finale `ahead` days away reads: whole on the day and once
    aired, falling linearly to none at `AIRING_AHEAD` + 1 days out, where it leaves the clock. One
    with no date at all (NaN) reads whole too, so the ×1 it reads off the clock never turns NaN."""
    return np.where(ahead > 0, np.clip(1 - ahead / (AIRING_AHEAD + 1), 0, 1), 1.0)


def finale_days(u: np.ndarray) -> np.ndarray:
    """The finale clock back in days since the finale: `_finale_u` undone."""
    return np.exp(u) - 8


def _dated(finale: np.ndarray | float, t: float) -> np.ndarray | bool:
    """Whose finale is on the clock: neither airing nor undated, which are no reason either way."""
    return finale - _day(t) <= AIRING_AHEAD


def finale_step(days: np.ndarray | float) -> np.ndarray:
    """`FINALE_PRIOR` as written: each step's lift over the days it reaches."""
    edges, lifts = zip(*FINALE_PRIOR, strict=True)
    return np.asarray(lifts)[np.searchsorted(edges, days)]


def entry_age_lift(runs: np.ndarray | float) -> np.ndarray:
    """`ENTRY_AGE_PRIOR` as written, over the runs since listed: log-linear in log(1 + runs)
    between its anchors, flat past them."""
    (r0, m0), (r1, m1) = ENTRY_AGE_PRIOR
    return np.exp(np.interp(np.log1p(runs), [math.log1p(r0), math.log1p(r1)], [math.log(m0), math.log(m1)]))


def _finale_prior() -> np.ndarray:
    """`FINALE_PRIOR`'s steps as a smooth curve over the finale grid."""
    g = _finale_grid
    step = np.log(finale_step(finale_days(g.g)))
    pad = len(g.taps) // 2
    smooth = np.convolve(np.pad(step, pad, mode="edge"), g.taps / g.taps.sum(), mode="valid")
    return np.exp(smooth)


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
    """One factor's O and E per run: λ at a decision pools them with `RECENCY`'s weights, and a
    taste facet's import at the oldest weight, under one shrinkage toward the prior — so a window
    counts by its own evidence and nothing is shrunk twice.

    The window's runs and as many again stay one by one, in float32; the runs before the window
    and before the kept ones are running totals, each added to in run order. A past rebuilt from
    what a `Resume` keeps therefore sums exactly as a full replay does, and no window subtracts two
    totals."""

    def __init__(self, prior, kappa: float, capacity: int, first: int = 0, rows=None, gone=None):
        self.prior = np.asarray(prior, dtype=float)
        self.kappa = kappa
        k = len(self.prior)
        kept = np.zeros((0, 2, k), dtype=np.float32) if rows is None else rows
        self.buf = np.zeros((len(kept) + capacity, 2, k), dtype=np.float32)
        self.buf[:len(kept)] = kept
        self.base, self.first, self.hi = first, first, len(kept)  # buf[i] is run base + i, kept from first
        self.gone = np.zeros((2, k), dtype=np.float32) if gone is None else gone.copy()
        # The runs before the window, added in run order from the total before the kept ones,
        # which a restore point therefore must not be within the window of.
        assert first == 0 or self.runs - RECENT_RUNS[1] >= first
        self.older = self.gone.copy()
        for r in range(first, max(self.runs - RECENT_RUNS[1], 0)):
            self.older += self.buf[r - first]

    @property
    def runs(self) -> int:
        return self.base + self.hi

    @property
    def kept(self) -> np.ndarray:
        """The runs kept one by one: what a `Resume` keeps with `gone`."""
        return self.buf[self.first - self.base:self.hi]

    def _at(self, run: int) -> int:
        return max(run, self.first) - self.base

    def record(self, obs=0.0, exp=0.0) -> None:
        self.buf[self.hi, 0], self.buf[self.hi, 1] = obs, exp
        self.hi += 1
        leaving = self.runs - 1 - RECENT_RUNS[1]  # the run this one pushes out of the window
        if leaving >= 0:
            self.older += self.buf[self._at(leaving)]
        # Twice the window, so an edit as far back as the window reaches replays from the edit.
        if self.runs - self.first > 2 * RECENT_RUNS[1]:
            self.gone += self.buf[self.first - self.base]
            self.first += 1

    def pooled(self, imported: tuple[np.ndarray, np.ndarray] | None = None) -> tuple[np.ndarray, np.ndarray]:
        p = self.runs
        recent_w, middle_w, old_w = RECENCY
        a, b = self._at(p - RECENT_RUNS[1]), self._at(p - RECENT_RUNS[0])
        middle = self.buf[a:b].sum(axis=0, dtype=np.float64)
        recent = self.buf[b:self.hi].sum(axis=0, dtype=np.float64)
        obs, exp = old_w * self.older.astype(np.float64) + middle_w * middle + recent_w * recent
        if imported is not None:
            obs, exp = obs + old_w * imported[0], exp + old_w * imported[1]
        return obs, exp

    def lam(self, imported=None, prior: np.ndarray | None = None) -> np.ndarray:
        m = self.prior if prior is None else prior
        obs, exp = self.pooled(imported)
        return (obs + self.kappa * m) / (exp + self.kappa)


class _Moment(NamedTuple):
    t: float
    C: np.ndarray  # the candidates' star rows
    verdict: np.ndarray  # judged only at now: before it, "" for every candidate
    hot: np.ndarray  # per candidate, at now, its `HOT_REASONS`: () when not hot; empty before now
    hot_finale: np.ndarray  # per candidate, at now, its airing blockers' latest finale (`_verdicts`); empty before now
    s: State
    priority: np.ndarray  # per star, 0 unlisted
    age_from: np.ndarray  # per star, where its entry age starts (`listing`)
    tag_of: dict[int, int]  # per listed star, the index in `_Now.tags` of its best entry's list
    rated: np.ndarray
    status: np.ndarray
    before: np.ndarray  # the rated media's indices in `Ledger.position`
    seen: np.ndarray  # when each one's status was logged


def _moment(cat: Catalogue, led: Ledger, t: float, exclude: int | None, tag_ix: dict[int | None, int], *, now: bool) -> _Moment:
    """The candidates at `t` (docs/features/recommender.md, "Candidates"), hot ones kept for the
    tiers, less `exclude`:
    whether the user went straight on after a run is the binge rate's question, not theirs. Only
    `now`'s are judged whole: before it, a verdict only tells waiting apart."""
    before, rated, status, seen = _as_of(led, t)
    active, priority, age_from, tag_of = listing(cat, led, t)
    lp = np.array([x.position for x in active], dtype=np.int64)
    s = state(cat, t, rated, status, lp)
    C = np.flatnonzero(s.candidate)
    v, hot, finale = _verdicts(cat, C, led, lp, s, dict(zip(rated.tolist(), status.tolist(), strict=True)), t, full=now)
    keep = v != "waiting"
    if exclude is not None:
        keep &= exclude != C
    if now:
        hot, finale = hot[keep], finale[keep]
    return _Moment(
        t, C[keep], v[keep], hot, finale, s, priority, age_from, {r: tag_ix[x] for r, x in tag_of.items()},
        rated, status, before, seen,
    )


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
            if f == "release":  # on its clock only
                ua, ok = x["rel_a"][~np.isnan(x["rel_a"])], ~np.isnan(x["rel"])
                obs = obs + _grid["release"].density(ua)
                exp = exp + len(ua) * _grid["release"].density(x["rel"][ok], w[ok] / w[ok].sum())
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
                s = np.nan_to_num(_grid["release"].at(ll, x["rel"]))
            elif f == "sector":
                s = ll[cat.sector_ix[idx]]
            elif f == "region":  # E within the sector already centres it
                s = ll[cat.region_ix[idx]]
            elif f == "genre":
                s = genre_reduce(cat.genres[idx].astype(float), ll)
            elif f == "length":
                s = _grid["length"].at(ll, np.log(cat.story_hours[idx]))
            else:
                s = cat.mal_band[idx] @ ll
            x["logW"] = x["logW"] + s
    return out


def _continues(cat: Catalogue, led: Ledger, T: float, row: int) -> bool:
    """Whether star `row` had a next part watchable right after `T`."""
    _, rated, status, _ = _as_of(led, T, inclusive=True)
    *_, continuation = _standing(cat, _day(T), rated, status, row, 1)
    return bool(continuation[0])


def offerable(cat: Catalogue, led: Ledger, run: Run) -> bool:
    """Whether the row could have offered `run`'s anime when it was picked: listed then, or with
    story left."""
    listed = any(cat.media_row[x.position] == run.row for x in _active(led.listed, led.listed_from, run.t))
    return listed or _continues(cat, led, run.t, run.row)


def binge_rate(cat: Catalogue, led: Ledger) -> tuple[int, int, float]:
    """At every natural event that left a next part watchable, did the user go straight on? The
    events, the times they did, and the rate under `BINGE_PRIOR`."""
    ev = led.natural
    n = k = 0
    for i, e in enumerate(ev[:-1]):
        if _continues(cat, led, e.end, e.row):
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


class Evidence(NamedTuple):
    """One factor with a population prior at now, as the nightly audit reads it (`recommender_audit`): the picks and
    the expected picks per class or grid point, pooled with the recency weights λ reads, in picks; and the
    prior λ shrinks them toward, a nested factor's centred over its parent's candidates. `at` is a
    curve's grid, None for classes."""
    obs: np.ndarray
    exp: np.ndarray
    prior: np.ndarray
    at: np.ndarray | None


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
    tags: list[int | None]  # the lists' ids, None for an entry whose list is gone
    genre_lam: np.ndarray
    enc: dict
    mal_since: np.ndarray  # runs since each MAL band was picked
    due_top: dict[str, tuple[np.ndarray, np.ndarray]]  # per facet, the value dominating each candidate's dueness and its runs since
    evidence: dict[str, Evidence]


def _visit(j: int, run: Run, M: _Moment, cat: Catalogue, led: Ledger, last: dict, visits: dict, in_C: bool) -> None:
    """Record what run `j` picked, for every later "runs since last picked". Taste facets record
    fresh starts only and each finale its own kind's picks; every since counts runs."""
    row, t = run.row, run.t
    fresh = not bool(M.s.continuation[row])
    if in_C:
        hours, start, finale = M.s.hours[row], M.s.start[row], M.s.finale[row]
    else:  # no candidate then: its own media's span, as `ledger` does
        own = np.array([p for e in led.natural[run.first: run.last + 1] for p in e.media])
        hours, start = run.hours, np.fmin.reduce(cat.start[own])
        finale = _last_finale(cat, np.zeros_like(own), own, 1)[0]
    if fresh:
        last["genre"][cat.genres[row]] = j
        last["sector"][cat.sector_ix[row]] = j
        last["region"][cat.region_ix[row]] = j
        last["mal"][cat.mal_band[row] > 0] = j
        if not math.isnan(u := float(_release_u(start, t))):
            visits["release"].append((u, j))
    last["length"][_soft_classes(np.array([hours]), LENGTH_BUCKETS, LENGTH_SOFT)[0] > 0] = j
    if row in M.tag_of:  # listed then, which needs the log to be whole
        last["list"][M.tag_of[row]] = j
    last["continuation"][int(not fresh)] = j
    if not math.isnan(u := float(_finale_u(finale, t))):
        visits["finale_fresh" if fresh else "finale_sequel"].append((u, j))


def _last_within(u: np.ndarray, pu: np.ndarray, pj: np.ndarray, bw: float) -> np.ndarray:
    """Per value in `u`, the latest run among the visits `(pu, pj)` within ±`bw` of it; -1 when none
    is, as for a NaN. A candidate's value moves with time, so no running answer stays exact: it is a
    range maximum over the visits in `pu` order. The window's ends round `u ± bw`, as `mass`'s do
    in `_replay`, where a pairwise test would round `u − pu`: the two part only within an ulp of an
    edge, which clock values built from whole days never come near."""
    out = np.full(len(u), -1, dtype=np.int64)
    order = np.argsort(pu)
    pu, pj = pu[order], np.r_[pj[order], -1]  # a window can end past the last visit, an index reduceat needs
    lo, hi = np.searchsorted(pu, u - bw, side="left"), np.searchsorted(pu, u + bw, side="right")
    hit = hi > lo
    if hit.any():
        out[hit] = np.maximum.reduceat(pj, np.c_[lo[hit], hi[hit]].ravel())[::2]
    return out


# --- A kept past ---------------------------------------------------------------------------------
# Position p is the past before run p: what the replay knows when it scores run p's decision.

_VISITED = ("release", "finale_fresh", "finale_sequel")


class Resume(NamedTuple):
    """A user's replayed past, kept so the next ranking replays only what changed since:
    docs/features/recommender.md, "Serving". A change to its layout bumps `VERSION`, which a kept
    past is checked against."""
    shape: str  # the tallies' classes and what a past moment reads beside the history (`_shape`)
    runs: int  # the runs replayed
    prints: np.ndarray  # `_prints` from `lowest` on
    rows: dict[str, np.ndarray]  # per tally, the runs kept one by one: their (O, E)
    gone: dict[str, np.ndarray]  # per tally, the total of the runs before them
    last: dict[str, np.ndarray]  # per `_visit` clock, its values at each position from `lowest` on
    visit_len: np.ndarray  # per such position, how many visits each `_VISITED` facet held
    visits: dict[str, np.ndarray]  # per `_VISITED` facet, every visit's (u, run)

    @property
    def first(self) -> int:
        """The first run kept one by one."""
        return self.runs - len(next(iter(self.rows.values())))

    @property
    def lowest(self) -> int:
        """The first position a replay can resume from."""
        return self.runs - len(self.visit_len) + 1

    def to_bytes(self) -> bytes:
        arrays: dict[str, Any] = {
            "version": np.array(version()), "shape": np.array(self.shape), "runs": np.array(self.runs), "prints": self.prints,
            "visit_len": self.visit_len, **{f"last.{k}": v for k, v in self.last.items()},
            **{f"rows.{k}": v for k, v in self.rows.items()}, **{f"gone.{k}": v for k, v in self.gone.items()},
            **{f"visits.{k}": v for k, v in self.visits.items()},
        }
        out = io.BytesIO()
        np.savez_compressed(out, **arrays)
        return out.getvalue()

    @classmethod
    def from_bytes(cls, blob: bytes) -> "Resume | None":
        """None for a past another `version()` kept, whose layout and numbers may both differ: the
        next ranking replays in full and keeps its own."""
        with np.load(io.BytesIO(blob), allow_pickle=False) as z:
            if str(z["version"]) != version():
                return None

            def part(prefix: str) -> dict[str, np.ndarray]:
                return {k.removeprefix(prefix): z[k] for k in z.files if k.startswith(prefix)}

            return cls(
                str(z["shape"]), int(z["runs"]), z["prints"], part("rows."), part("gone."), part("last."),
                z["visit_len"], part("visits."),
            )


def _shape(cat: Catalogue, led: Ledger, tags: list[int | None]) -> str:
    """What a kept past depends on beside the user's own history: a change replays in full."""
    return hashlib.sha256(repr((
        cat.genre_names, np.unique(cat.sector).tolist(), np.unique(cat.region).tolist(), tags,
        led.listed_from,
    )).encode()).hexdigest()[:16]


def _prints(cat: Catalogue, led: Ledger, natural: set[int]) -> list[str]:
    """Per position, a fingerprint of the history before it: the runs so far and every rating
    (natural or not), status and watchlist change their decisions read. Media and anime go by id,
    not by catalogue position, which moves as the catalogue grows. Where two lists of prints part
    is the first position a replay redoes."""
    mid = np.fromiter(cat.position_of, np.int64, len(cat.position_of))
    # A moment reads a rating and a status from before it (`_moment`) but a list change from its
    # own instant on (`_active`): at one instant, list changes come first, (t, 0) < (t, 1) ≤ (run.t, 1).
    items = sorted(
        (item[0], repr(item)) for item in [
            ((t, 1), int(mid[p]), rt, p in natural)
            for p, t, rt in zip(led.position.tolist(), led.t.tolist(), led.rating.tolist(), strict=True)
        ] + [
            ((t, 1), "status", int(mid[led.position[i]]), st)
            for i, t, st in zip(led.log_media.tolist(), led.log_t.tolist(), led.log_status.tolist(), strict=True)
        ] + [((x.since, 0), "listed", int(mid[x.position]), x.priority, x.tag, x.age_from) for x in led.listed]
        + [((x.until, 0), "unlisted", int(mid[x.position])) for x in led.listed if x.until < math.inf]
    )
    h = hashlib.blake2b(digest_size=8)
    prints = [h.hexdigest()]
    k = 0
    for run in led.runs:
        while k < len(items) and items[k][0] < (run.t, 1):
            h.update(items[k][1].encode())
            k += 1
        events = [(e.t, e.end, e.hours, mid[list(e.media)].tolist()) for e in led.natural[run.first: run.last + 1]]
        h.update(repr((int(cat.anime_id[run.row]), events)).encode())
        prints.append(h.hexdigest())
    return prints


def _restore_point(kept: Resume | None, shape: str, prints: list[str]) -> int:
    """The latest position `kept` holds whose history is unchanged: 0, a full replay, when it holds
    none — a change before its reach, a new shape or nothing kept."""
    if kept is None or kept.shape != shape:
        return 0
    for p in range(min(kept.runs, len(prints) - 1), kept.lowest - 1, -1):
        if prints[p] == kept.prints[p - kept.lowest]:
            return p
    return 0


def _keep(
    shape: str, prints: list[str], tallies: dict[str, _Tally],
    snapshots: dict[int, tuple[dict[str, np.ndarray], np.ndarray]], visits: dict[str, list[tuple[float, int]]],
) -> Resume:
    """The past to keep at the end of a replay: every position snapshotted is one a later replay
    can resume from."""
    runs = len(prints) - 1
    lowest = min(snapshots)
    positions = range(lowest, runs + 1)
    return Resume(
        shape, runs, np.array(prints[lowest:], dtype="U16"),
        {name: t.kept for name, t in tallies.items()}, {name: t.gone for name, t in tallies.items()},
        {f: np.stack([snapshots[p][0][f] for p in positions]) for f in snapshots[runs][0]},
        np.stack([snapshots[p][1] for p in positions]),
        {f: np.array(visits[f], dtype=float).reshape(-1, 2) for f in _VISITED},
    )


def _replay(cat: Catalogue, led: Ledger, now: float, kept: Resume | None = None) -> tuple[_Now | None, Resume]:
    """Walk the user's runs in order, scoring each decision with what came before it and then
    adding its pick's O and E; return the model at `now` (None when nothing is a candidate) and
    the past to keep. With `kept`, the walk starts where the history last changed, if it can."""
    runs = led.runs
    R = len(runs)
    run_t0 = np.array([r.t for r in runs], dtype=float)
    tags: list[int | None] = sorted({x.tag for x in led.listed}, key=lambda t: -1 if t is None else t) or [None]
    tag_ix = {t: i for i, t in enumerate(tags)}
    nG, nB, nT = cat.genres.shape[1], cat.mal_band.shape[1], len(tags)
    nS, nR = int(cat.sector_ix.max(initial=-1)) + 1, int(cat.region_ix.max(initial=-1)) + 1
    natural_pos = {p for e in led.natural for p in e.media}
    shape, prints = _shape(cat, led, tags), _prints(cat, led, natural_pos)
    start = _restore_point(kept, shape, prints)
    reach = R - RECENT_RUNS[1]  # the first position a later replay may resume from

    def from_start(name: str, prior, kappa: float) -> _Tally:
        if not start:
            return _Tally(prior, kappa, R)
        assert kept is not None
        first = kept.first
        return _Tally(prior, kappa, R - start, first, kept.rows[name][:start - first], kept.gone[name])

    finale_prior = _finale_prior()
    est = {f: from_start(f, prior, kappa) for f, (prior, kappa) in {
        "priority": (PRIORITY_PRIOR, KAPPA_STRUCT),
        "list": (np.ones(nT), KAPPA_TASTE),
        "entry_age": (entry_age_lift(np.expm1(_grid["entry_age"].g)), KAPPA_STRUCT),
        "continuation": (CONTINUATION_PRIOR, KAPPA_STRUCT),
        "momentum": (np.ones(len(_grid["momentum"].g)), KAPPA_TASTE),
        "finale_fresh": (finale_prior, KAPPA_STRUCT),
        "finale_sequel": (finale_prior, KAPPA_STRUCT),
        "release": (np.ones(len(_grid["release"].g)), KAPPA_TASTE),
        "genre": (np.ones(nG), KAPPA_TASTE),
        "sector": (np.ones(nS), KAPPA_TASTE),
        "region": (np.ones(nR), KAPPA_TASTE),
        "length": (np.ones(len(_grid["length"].g)), KAPPA_TASTE),
        "mal": (np.ones(nB), KAPPA_TASTE),
    }.items()}
    due = {f: from_start(f"due.{f}", np.ones(len(_grid["dueness"].g) + 1), KAPPA_TASTE) for f in DUE}
    tallies = {**est, **{f"due.{f}": t for f, t in due.items()}}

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

    watchable_after = cache(partial(_continues, cat, led))

    last = {
        "genre": np.full(nG, -1), "sector": np.full(nS, -1), "region": np.full(nR, -1),
        "length": np.full(len(LENGTH_BUCKETS) + 1, -1), "mal": np.full(nB, -1), "list": np.full(nT, -1),
        "continuation": np.full(2, -1),
    }
    visits: dict[str, list[tuple[float, int]]] = {f: [] for f in _VISITED}
    # Per position within reach, the clocks and the visit counts a replay from there starts with.
    snapshots: dict[int, tuple[dict[str, np.ndarray], np.ndarray]] = {}
    if start:
        assert kept is not None
        for p in range(max(kept.lowest, reach), start):
            snapshots[p] = ({f: v[p - kept.lowest] for f, v in kept.last.items()}, kept.visit_len[p - kept.lowest])
        last = {f: v[start - kept.lowest].copy() for f, v in kept.last.items()}
        for f, n_ in zip(_VISITED, kept.visit_len[start - kept.lowest].tolist(), strict=True):
            visits[f] = [(u, int(r)) for u, r in kept.visits[f][:n_].tolist()]
    m: _Now | None = None
    for j in range(start, R + 1):
        at_now = j == R
        if j >= reach:
            snapshots[j] = ({f: v.copy() for f, v in last.items()}, np.array([len(visits[f]) for f in _VISITED]))
        t = now if at_now else runs[j].t
        M = _moment(cat, led, t, runs[j - 1].row if 0 < j < R else None, tag_ix, now=at_now)
        C, n = M.C, len(M.C)
        if at_now and not n:
            break
        if not at_now and runs[j].row not in C:  # a pick that was no candidate: nothing to weigh
            for tally in tallies.values():
                tally.record()
            _visit(j, runs[j], M, cat, led, last, visits, False)
            continue

        logged = t >= led.listed_from
        prio = M.priority[C].astype(np.int64)
        listed = prio > 0
        tag_c = np.array([M.tag_of.get(int(r), -1) for r in C], dtype=np.int64)
        cont = M.s.continuation[C]
        fresh = ~cont
        n_before = int(np.searchsorted(run_t0, t, side="left"))
        entry_runs = n_before - np.searchsorted(run_t0, np.where(listed, M.age_from[C], t), side="left")
        last_seen = np.full(len(cat.anime_id), -math.inf)  # per star, its latest status before t
        np.maximum.at(last_seen, cat.media_row[M.rated], M.seen)
        # Momentum counts only when the next part was already watchable when the user last
        # watched the franchise: how fast the studio made it cannot be the user's momentum.
        eligible = np.zeros(n, dtype=bool)
        momentum_runs = np.zeros(n)
        for i in np.flatnonzero(cont).tolist():
            T = float(last_seen[C[i]])
            if -math.inf < T and watchable_after(T, int(C[i])):
                eligible[i] = True
                momentum_runs[i] = n_before - np.searchsorted(run_t0, T, side="right")
        finale = _finale_u(M.s.finale[C], t)
        ahead = M.s.finale[C] - _day(t)  # days to the finale, ≤ 0 once aired
        fade = _finale_fade(ahead)
        enc: dict = {
            "priority": _onehot(prio, 4),
            "list": _onehot(np.where(listed, tag_c, -1), nT),
            "entry_age": np.log1p(np.maximum(entry_runs, 0)).astype(float),
            "continuation": _onehot(cont.astype(np.int64), 2),
            "momentum": np.log1p(np.maximum(momentum_runs, 0)),
            "finale_fresh": finale, "finale_sequel": finale,
            "release": _release_u(M.s.start[C], t),
            "genre": cat.genres[C].astype(float),
            "sector": _onehot(cat.sector_ix[C], nS),
            "region": _onehot(cat.region_ix[C], nR),
            "length": np.log(np.maximum(M.s.hours[C], MIN_HOURS)),
            "mal": cat.mal_band[C],
        }

        # The candidates each factor reads; it is ×1 on the rest.
        scope = {
            **dict.fromkeys(FRESH_SIDE, fresh), "finale_sequel": cont,
            "list": listed, "entry_age": listed, "momentum": eligible,
        }
        for f in _VISITED:  # and a clock only those on it
            scope[f] = scope[f] & ~np.isnan(enc[f])

        level, imp_rows = imports_at(t)
        logW = np.zeros(n)
        before_f: dict[str, np.ndarray] = {}
        static: dict[str, np.ndarray] = {}
        lams: dict[str, np.ndarray] = {}
        evidence: dict[str, Evidence] = {}
        for f in ORDER:
            before_f[f] = logW
            w = np.exp(logW - logW.max())
            if f == "site":  # fixed, every candidate, centred within each kind
                static[f] = _centre(enc["mal"] @ _SITE_LOG, w, cont.astype(np.int64))
                logW = logW + static[f]
                continue
            prior = est[f].prior
            parent = scope.get(f) if f in _grid else None
            # A nested factor's prior shape averages ×1 over its parent. On the finale curves it is
            # centred unfaded: the fade scales each candidate's log λ by its own share, so no one
            # divisor of λ centres what is read, and while a finale is ahead the parent reads a
            # little off ×1, by the weight of the shows ahead: small but for a season-end week.
            if parent is not None and parent.any():
                m_b = np.exp(_grid[f].at(np.log(prior), enc[f]))
                prior = prior / float((w[parent] * m_b[parent]).sum() / w[parent].sum())
            lam = est[f].lam(level.get(f), prior)
            lams[f] = lam
            if at_now and est[f].kappa == KAPPA_STRUCT:  # a population prior, what the audit checks
                obs, exp = est[f].pooled(level.get(f))
                mass, at = (_grid[f].taps.sum(), _grid[f].g) if f in _grid else (1.0, None)  # a pick's kernel mass
                evidence[f] = Evidence(obs / mass, exp / mass, prior, at)
            e, ll = enc[f], np.log(lam)
            if f == "genre":
                x = genre_reduce(e, ll)
            elif f in _grid:
                x = _grid[f].at(ll, e)
            else:
                x = e @ ll
            if f in scope:
                x = np.where(scope[f], x, 0.0)
            if CONCEPT[f] == "finale":
                x = x * fade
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
        for f in _VISITED:
            u = enc[f]
            since = np.zeros(n)
            bw = _grid[f].bw
            if visits[f]:  # a visit counts within one width
                pu, pj = (np.array(col) for col in zip(*visits[f], strict=True))
                last_j = _last_within(u, pu, pj, bw)
                since = np.where(last_j >= 0, j - last_j, 0)
            order = np.argsort(u)  # an off-clock NaN sorts last, past every window
            us, cw = u[order], np.r_[0, np.cumsum((W_all * scope[f])[order])]
            mass = cw[np.searchsorted(us, u + bw, side="right")] - cw[np.searchsorted(us, u - bw, side="left")]
            lx = np.where(since > 0, np.log(np.maximum(since * mass / W_sum, 1e-300)), np.nan)
            items[f] = (np.arange(n), np.ones(n), lx, np.full(n, -1), since.astype(float))
        dueness: dict[str, np.ndarray] = {}
        due_top: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        for f in DUE:
            c, w_, lx, value, ago = items[f]
            logD = np.log(due[f].lam())
            li = np.where(np.isnan(lx), logD[-1], _grid["dueness"].at(logD[:-1], np.nan_to_num(lx)))
            num, den = np.zeros(n), np.zeros(n)
            weight = np.abs(li) if f == "genre" else w_  # genres reduce as `genre_reduce` does
            np.add.at(num, c, weight * li)
            np.add.at(den, c, weight)
            dueness[f] = np.where(den > 0, num / np.where(den > 0, den, 1), 0.0)
            if f in scope:
                dueness[f] = np.where(scope[f], dueness[f], 0.0)
            if CONCEPT[f] == "finale":  # no timing off a finale ahead (why: docs/features/recommender.md, "The ranking")
                dueness[f] = np.where(ahead > 0, 0.0, dueness[f])
            if at_now and len(c):  # per candidate, the value dominating its dueness
                o = np.lexsort((-np.abs(li) * w_, c))
                top = o[np.r_[True, c[o][1:] != c[o][:-1]]]
                val, sn = np.full(n, -1), np.full(n, -1.0)
                val[c[top]], sn[c[top]] = value[top], ago[top]
                due_top[f] = (val, sn)

        if at_now:
            bonus, predicted, near = _bonuses(cat, led, M, cont)
            m = _Now(
                M, j, static, dueness, bonus, predicted, near, listed, cont, eligible, momentum_runs, entry_runs,
                tag_c, tags, lams["genre"], enc, mal_since, due_top, evidence,
            )
            break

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
                tally.record()
                continue
            w = _norm(before_f[f][sub])
            e = enc[f]
            if f in _grid:
                tally.record(_grid[f].density(e[[pi]]), _grid[f].density(e[sub], w))
            else:
                tally.record(e[pi], w @ e[sub])
        for f, tally in due.items():
            c, w_, lx, *_ = items[f]
            sub = within[f]
            if sub is None:
                tally.record()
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
            tally.record(np.r_[_grid["dueness"].density(lxo[dated], wo[dated]), wo[~dated].sum()], E)
        _visit(j, runs[j], M, cat, led, last, visits, True)
    # Handed back as the same object when nothing was replayed, which the service reads to skip
    # writing it again.
    return m, kept if kept is not None and start == R == kept.runs else _keep(shape, prints, tallies, snapshots, visits)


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
    held: bool  # in the hot tier: hot and not admitted by the user's level (`admits`), so ranked after the rest
    heading: str | None  # `_heading`; None when no line lifts it
    lines: tuple[Line, ...]
    hot: tuple[str, ...] = ()  # why it reads hot (`HOT_REASONS`), whatever the level


def _band(top_percent: float) -> int:
    """The hard MAL band the tile's label shows (inclusive upper edges), unscored last."""
    return len(MAL_BANDS) + 1 if math.isnan(top_percent) else bisect_left(MAL_BANDS, top_percent)


def _year(day: float) -> int:
    return (EPOCH + timedelta(days=int(day))).year


def _facts(i: int, concept: str, m: _Now, cat: Catalogue, rate: float) -> dict[str, Any]:
    """What a concept's line names for candidate `i`: ids, not names, for what can be renamed or
    depends on the reader's title language — the reading resolves them."""
    M = m.M
    r = int(M.C[i])
    if concept == "watchlist":
        if not m.listed[i]:
            return {"priority": 0}
        tag = m.tags[m.tag_c[i]] if m.tag_c[i] >= 0 else None
        return {"priority": int(M.priority[r]), "list_id": tag, "listed_ago": int(m.entry_runs[i])}
    if concept == "continuation":
        if not m.cont[i]:
            return {"continues": False}
        if not m.eligible[i]:
            return {"continues": True}
        k = int(m.momentum_runs[i])
        return {"continues": True, "in_import": True} if k >= m.j else {"continues": True, "last_watched_ago": k + 1}
    if concept == "finale":
        return {"days": int(_day(M.t) - M.s.finale[r])}
    if concept == "release":
        return {"year": _year(M.s.start[r])}
    if concept == "genre":
        ll = np.log(m.genre_lam)
        own = sorted(np.flatnonzero(cat.genres[r]).tolist(), key=lambda g: -abs(ll[g]))[:2]
        return {"genres": [cat.genre_names[g] for g in own]}
    if concept == "galaxy":
        return {"sector_id": int(cat.sector[r]), "region_id": int(cat.region[r])}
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
        return {"score": float(cat.mal[r]), "votes": round(float(cat.votes[r]))}
    return {"rate": rate}  # next_part


def _timing(i: int, concept: str, m: _Now, cat: Catalogue) -> dict[str, Any] | None:
    """The clock of the value dominating a concept's dueness, when that dueness alone passes the
    line floor: which facet, what was picked, how many anime ago (None: never; `in_import`: only
    in the import), and the dueness's own multiplier, so a line without one plainly had little."""
    facets = [f for f in DUE if CONCEPT[f] == concept]
    up, down = _FLOOR_LOG
    due = sum(m.due[f][i] for f in facets)
    if down < due < up:  # a concept without dueness sums to 0, inside the floor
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
        elif f == "release":  # the start years the release kernel counts: ages a with |a² − u| ≤ bw
            u, bw, today = m.enc["release"][i], BANDWIDTH["release"], _day(m.M.t)
            what["first_year"] = _year(today - math.sqrt(u + bw) * 365.25)
            what["last_year"] = _year(today - math.sqrt(max(0.0, u - bw)) * 365.25)
    return {
        "facet": f, **what, "multiplier": math.exp(due),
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


def _heading(lines: tuple[Line, ...]) -> str | None:
    """The strongest line of the family whose lines lift the tile most."""
    up = [ln for ln in lines if ln.multiplier > 1]
    lift: defaultdict[str, float] = defaultdict(float)
    for ln in up:
        lift[FAMILY[ln.concept]] += math.log(ln.multiplier)
    if not lift:
        return None
    top = max(lift, key=lift.__getitem__)
    return max((ln for ln in up if FAMILY[ln.concept] == top), key=lambda ln: ln.multiplier).concept


class Ranking(NamedTuple):
    tiles: list[Tile]
    kept: Resume  # the past to resume the next ranking from
    evidence: dict[str, Evidence]  # per factor with a population prior, empty with no candidate
    binge: tuple[int, int, float]  # `binge_rate`
    # The candidates whose readiness reads hot, whatever the level, each with its reasons and its
    # airing blockers' latest finale day (`_verdicts`): what the hot log keeps.
    hot_anime: dict[int, tuple[tuple[str, ...], float]]


# The finale levels: how many days ahead the latest finale of what airs may be.
FINALE_WITHIN = {"finale_7_days": 7, "finale_3_days": 3, "finale_1_day": 1}


def admits(level: str, hot: tuple[str, ...], finale: float, t: float) -> bool:
    """Whether the hot level lets an anime that reads hot for `hot`'s reasons, the latest finale
    of what airs among its blockers on day `finale` (inf undated), rank with the rest at `t`:
    each level admits a subset of the one before (docs/features/recommender.md, "The hot tier")."""
    if level == "all":
        return True
    if level == "none" or "soon" in hot:
        return False
    return level == "airing" or finale - _day(t) <= FINALE_WITHIN[level]


def rank(cat: Catalogue, led: Ledger, now: float, *, level: str = "all", kept: Resume | None = None) -> Ranking:
    """The user's whole ranking at `now`: every candidate with its verdict and its reasons, by
    score, the hot ones the hot `level` doesn't admit (`admits`) after all the rest. `kept` is a
    past an earlier ranking kept, replayed only from where the history changed."""
    m, past = _replay(cat, led, now, kept)
    straight_on = binge_rate(cat, led)
    if m is None:
        return Ranking([], past, {}, straight_on, {})
    n = len(m.M.C)
    conc = {c: np.zeros(n) for c in CONCEPTS}
    for parts in (m.static, m.due):
        for f, v in parts.items():
            conc[CONCEPT[f]] += v
    for c, v in m.bonus.items():
        conc[c] += v
    total = np.sum(list(conc.values()), axis=0)
    rate = straight_on[2]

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

    held = np.zeros(n, dtype=bool)
    hot_anime: dict[int, tuple[tuple[str, ...], float]] = {}
    for i in np.flatnonzero(m.M.verdict == "hot").tolist():
        held[i] = not admits(level, m.M.hot[i], m.M.hot_finale[i], now)
        hot_anime[int(cat.anime_id[m.M.C[i]])] = (m.M.hot[i], float(m.M.hot_finale[i]))
    by_score = np.argsort(-total, kind="stable")
    order = np.r_[by_score[~held[by_score]], by_score[held[by_score]]]
    tiles = []
    for position, i in enumerate(order.tolist(), start=1):
        lines = _lines(i, {c: float(conc[c][i]) for c in shown}, m, cat, rate)
        tiles.append(Tile(
            anime_id=int(cat.anime_id[m.M.C[i]]), rank=position, verdict=str(verdict[i]), held=bool(held[i]),
            heading=_heading(lines), lines=lines, hot=m.M.hot[i],
        ))
    return Ranking(tiles, past, m.evidence, straight_on, hot_anime)
