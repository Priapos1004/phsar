# Ratings

What a user records about something they watched: a score, a watch status, a
free-text note, and the optional attribute scales on `RatingAttributes`.
Everything the `/ratings` page, the rating card and the spoiler frontier read
starts here.

**Code**: `services/rating_service.py` (writes, guards, projections) →
`daos/rating_dao.py` + `daos/watch_event_dao.py` (the SQL) → `models/ratings.py`,
`models/watch_event.py`, `models/rating_search.py`.

## A rating is per media

There is no anime-level rating table. `Ratings` carries `(user_id, media_id)`
under a `unique_user_media_rating` constraint, and "rate the whole anime" is a
bulk write of one row per media. What the shape buys downstream:

- A `LEFT JOIN Ratings ON (media_id, user_id)` is **0-or-1**, so it can never fan
  a media row set out. Every per-user projection that joins this way depends on
  it, hardest where the joined column feeds an aggregate — each such join is
  `rating_dao.rating_of`, whose docstring carries the invariant.
- Ratings survive merge and split — see [relations.md](relations.md). Only the
  anime a rating rolls up into changes, which is why anything aggregated per
  anime is computed live rather than stored.

## Watch status

A `WatchStatus` enum (`completed` / `on_hold` / `dropped`) on `Ratings`.
`on_hold` is split out from `dropped` so a future "continue watching"
recommendation can resume paused-but-not-abandoned shows; both carry
`episodes_watched`.

## Guards on a write

`_upsert_single_rating` is the shared core of the single and bulk paths, so both
are guarded identically.

- **Not-yet-aired.** A *fresh* rating on a media that is not `Media.is_rateable`
  raises `CannotRateUnairedError`; an existing rating stays editable so a
  correction isn't trapped once the show airs. The frontend hides those media —
  this backstops a direct or stale call. A bulk write with an unaired member
  aborts the whole batch.
- **Episode clamp.** `episodes_watched` is clamped to `[0, media.episodes]`, or
  to `[0, UNKNOWN_EPISODES_CAP]` when the catalogue has no episode total. A
  server backstop for the client's input clamp, so a direct call can't store
  INT_MAX. This is about the stored value, not the chart — the watch-time stat
  clamps too.
- **Bulk note placement.** `bulk_upsert_ratings` puts the note on the
  chronologically-**last** main media, via the shared
  `filter_service.select_note_target_index(media_list, latest=True)` that bulk
  watchlist calls with `latest=False`. Intrinsic media order, so it is invariant
  to request and click order; an `aired_from` tiebreak falls back to request
  order on same-date ties (two same-season movies, say).
- **Bulk contract — completed, full-run only.** Bulk rating is a whole-anime "I
  finished this" action, so `watch_status` / `episodes_watched` live on
  `RatingCreate` but deliberately **not** on `RatingBase` / `RatingBulkCreate`;
  the bulk path pins every media to `completed` plus `media.episodes`. Keeping
  them off the bulk schema means the endpoint cannot advertise inputs it
  ignores, nor produce a dropped rating claiming the full run.

Every write takes [the user's lock](../../.claude/rules/backend.md#a-users-writes-queue), per user
rather than per rating because the spoiler frontier spans an anime's media.

## Watch events and rewatch

`watch_events` logs every status a user's media reached: a row is the status, when the media
reached it (`watched_at`) and its episodes then. `watched_count` is the number of its `completed`
rows (`WatchEventDAO.counts_for_user_media_ids`, one grouped query batched into
`_ratings_to_out`), never stored.

**The `watch_events_log` trigger on `ratings` writes it**, so no write path can skip it; only a
rewatch is the service's (`log_rewatch` appends a `completed` row). A write reads the media's
latest event and:
- logs its status when there is none, dated at the rating's creation, or when it moves to
  `completed` from on hold or dropped. Progress is never churn, so a pause and the completion after
  it stay two events however close;
- moves the latest event's episodes in place while the status holds;
- on a downgrade from `completed`, gives the first completion of the trailing run the new status
  at its own time and deletes the completions after it. A downgrade says the media was never
  finished, so it can't have been rewatched;
- swaps on hold and dropped in place within a day of the latest event, as a correction;
  later it logs a new event;
- deletes a rewritten event that lands on the status before it, which takes the episodes.

**A media's events live and die with its rating.** Their foreign key to the rating cascades its
deletion, account and media deletion included.

## Rated state and coverage

How far the user has got with an anime is one `RatedState`, computed from
per-anime counts (`RatingDAO.get_anime_coverage`) by `_rated_state` — the first
row that matches:

| State | Reached when |
|---|---|
| `all` | every rateable media carries a `completed` rating |
| `main` | every rateable main-story media carries a `completed` rating |
| `dropped` | a rateable main-story media is dropped |
| `on_hold` | a rateable main-story media is on hold |
| `in_progress` | anything else rated |
| `none` | nothing rated |

Search filters by it ([search.md](search.md#personal-filters-and-sort)), and
`get_rating_coverage` (`GET /ratings/coverage`) serves it per anime, with the user's score
for it (`your_rating_key`, [search.md](search.md#sorting)) and that score's rank among theirs
(by `own_score_ranking`'s rule). The card's coverage indicator shows a coarser view of it, derived in
the frontend (`utils/ratingCoverage.ts`): `all`, `main`, and `some` for every incomplete state.

`dropped` and `on_hold` are opinions rather than completions, so they hold an anime
below `main`: dropping a side story still leaves `main` reachable, dropping a main
does not. The `/ratings` page's badge reads every rated media instead, so it shows an
anime dropped that the state calls `in_progress` when the dropped media is a side
story. Both completion states also require at least one **rateable** main-story
media — the guard, and why it is needed, are on `_rated_state`.

Rateable means `Media.is_rateable`, the same predicate the unaired guard above
refuses on. Anime with no rating are **absent** from the counts — that absence is
`none` — so the coverage response leaves them out rather than reporting them
untouched; that comes from the query scope, described on
`RatingDAO.get_anime_coverage`.

## The scores projection

`get_rating_score_items` is a deliberate **one-query, two-consumer** projection.
`RatingScoreItem` is intentionally wide (cover, MAL score and votes, per-episode
`duration_seconds`, `episodes_watched`, season, `relation_type`, `created_at`,
attributes) so both the RatingCard consistency helper and the whole `/ratings`
page (list + stats) derive from one fetch — there is no per-user stats endpoint.
The criteria for splitting it later are in the `RatingScoreItem` docstring.

Every field being a **scalar** is what lets `RatingDAO.get_all_for_score_items`
serve it as one flat projection, genres and studios via `array_agg` with no ORM
hydration; a field needing a relationship traversal would reintroduce a round
trip per collection. `/watchlist/items` is built the same way, and both share
`media_genre_names()` / `media_studio_names()` in `daos/media_projections.py` so
their array ordering cannot diverge.

Listing routes order newest-first through `base_dao.recency_order` — the
primary-key tiebreak is load-bearing, see
[database.md](../../.claude/rules/database.md).

## Notes are searchable

Notes are embedded for search — see [search.md](search.md#notes-search).

## Coupling to other subsystems

- **Spoilers** — a rating write moves the frontier: [spoilers.md](spoilers.md).
- **Watchlist** — independent by design; the only link is the inline remove a
  rating offers on a listed media ([USER_FLOWS.md](../../phsar/frontend/USER_FLOWS.md) §7.4).
- **Readiness** — a rated media still counts as content:
  [readiness.md](readiness.md).
- **Search** — filters by the rated state and sorts by your ratings:
  [search.md](search.md#personal-filters-and-sort).

---

**Why it is this way**
- [Ratings backend](../../compound-docs/2026-04-04-v0.9.0-ratings-backend.md) — the original model and its media-level decision
- [Ratings QoL](../../compound-docs/2026-06-22-v0.14.10-ratings-qol.md) — watch status replacing the dropped boolean, and watch events
- [Further QoL](../../compound-docs/2026-06-22-v0.14.11-further-qol.md) — the rating-consistency helper
- [Ratings page](../../compound-docs/2026-06-23-v0.14.12-ratings-page.md) — the one-fetch page and its projection
- [Ratings ↔ watchlist coupling](../../compound-docs/2026-07-26-v0.15.1-ratings-watchlist-coupling.md) — why the two stay independent
- [Recommender](../../compound-docs/2026-11-12-v0.16.6-recommender.md) — why the watch-status log merges what it does, and why its events go with their rating
- [Small fixes v2](../../compound-docs/2026-12-22-v0.16.9-small-fixes.md) — why a user's writes queue behind one lock
