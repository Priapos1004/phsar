# Recommender

A per-user ranking of every anime the user could start next, each with its verdict and the
reasons behind it. The ranking reads the user's own history and watchlist
and compares anime on the [galaxy map](galaxy.md)'s distance.

**Code**: `services/recommender_compute.py` (the numerics, app-free) ←
`services/recommender_service.py` (its inputs, and the stored ranking's refresh) ←
`daos/recommendation_dao.py`
(the catalogue as the map sees it, the franchise signals readiness reads, the key's inputs, the
stored ranking, the past it keeps, the exposure log and the watchlist's log), `RatingDAO.history`
and `WatchEventDAO.log`.
`services/recommender_audit.py` audits the nightly refresh, which
`services/recommender_dispatcher.py` runs. `models/recommendation.py` holds what it stores, the
`*_event` models the logs it reads. Search serves it, and `routers/media.py` one anime's of it,
the reasons as `schemas/recommendation_schema.py` gives them.

## The natural history

The order a user watched in is evidence only where it is real. Most users start by rating
their whole past in a few sittings, so those days carry no order.

**An event is a media started or finished** (`media_events`): its start, the first status its
[watch-status log](ratings.md#watch-events-and-rewatch) holds, and its first completion when that
came later, and each rewatch after it. The start carries the episodes logged before the finish,
the finish the rest of its watch time, a rewatch the whole of it. One anime's media on one day are
one event.

**A day is implausible** when at least `IMPORT_MIN_ANIME` anime had an event on it and
their watch time exceeds `WATCH_HOURS_PER_DAY` per day since the previous day with one. Time
away earns watch time, so a catch-up after a holiday stays natural, while an import —
hundreds of hours in a day — does not.

**The natural history starts after the import.** The import is an implausible day within
`IMPORT_GAP_DAYS` of the first rating, plus every further implausible day less than that gap
after the previous one. Without one, the history starts at the first rating. A later
implausible day is left out of the order as well. Every rated anime still counts for taste,
import or not.

A slow import, a few anime a day, is indistinguishable from watching, so the user can pick the
rating their history starts at (`history_start_rating_id`); deleting that rating returns them to
the detected start. A rating rather than a day, because the first natural rating can share its
day with the import's last: under a pick, events before its start count for taste only, and its
own day is judged from its start on. `/ratings/history-start` reads and sets it, over the
ledger's own import rule (`natural_events`).

## Candidates

An anime is a candidate when it is on the [galaxy map](galaxy.md), has an aired main-story media
and is one of:

- untouched, or started with an aired main-story media not completed and none dropped — the
  rated states `none`, `in_progress` and `on_hold` ([ratings](ratings.md#rated-state-and-coverage)),
  a paused season counting as story left. `state` reaches this through the media, and a test
  pins it to `_rated_state`;
- listed with an aired media, whatever its state: the list is explicit intent, a planned
  rewatch included.

A media has aired once MAL's status says so and its air date, when it has one, has come.

**A past moment reads each media as it stood then**: its latest status in the log before that
moment, so a show paused then and finished since was a continuation then.

Finished, unlisted anime are not ranked: complete rewatches are too hard to predict yet. A rewatch
of one is still a run, weighed nowhere, so every clock of runs since a value was picked sees it.

**Readiness gates them.** A candidate takes the [readiness](readiness.md) verdict: over what
the user listed of it, on every list, once some of that has aired; otherwise over readiness's
[F](readiness.md#the-verdict) as though it were listed — so an airing season or one due next
season makes it hot.
A list holding only an unannounced sequel commits to nothing yet, so the season the user has
left can read ready here where the watchlist reads Waiting. A `waiting` anime — nothing to
watch until a sequel lands — is never a candidate, nor is a `hot` one with nothing to start
now: its rewatch belongs to when the sequel lands, though the watchlist shows it Hot. Any other
`hot` one goes to the [hot tier](#verdicts-the-hot-tier-and-reasons) unless the user's hot level
admits it: ratings land at the finale,
so a weekly watcher and a finale-week binge look the same in the data, and only the user can
say which they are.

## What a pick commits to

Users plan watch time per franchise, so a candidate's length is everything picking it would
start:

- **listed**: the listed aired media, earlier seasons listed for a rewatch included;
- **unlisted**: the aired main-story media not completed.

Walking those media in `chronological_media_key` order, a
[standalone](readiness.md#the-standalone-rule) media is a commitment of its own. When it comes
first it stands alone, and later it ends the sum.

## The ranking

Every number in it is a **per-user estimate with a meaning**, not a fitted weight: how much
more often the user picked a class than the candidates of their past picks would have led to
expect. Per factor and class,

    λ = (O + κ·m) / (E + κ)

`O` counts the user's natural picks in the class, `E` the picks expected there among the
candidates of each past pick, and `m` is a prior that `κ` expected picks of evidence outweigh:
with no history λ is the prior, and a class never picked keeps `κ·m` rather than reading zero.
An ordered value — finale, release, length, entry age, momentum — is kernel-smoothed
(`BANDWIDTH`), so a pick counts toward its neighbours too and no bucket edge splits them. On such
a curve κ counts kernel density, a fraction of a pick, so its prior gives way sooner than a
class's.

**A pick is a run**: consecutive events of one anime, whatever the days between, are one
pick, dated at its first, with their watch time summed (`Ledger.runs`). A show paused and then
finished with nothing between is one pick from its start; another anime between makes three.
Every count of picks, and every "anime ago" a reason names, is in runs.

**One pool, weighted by recency.** The runs within `RECENT_RUNS` of the moment, the older ones,
and for the taste facets (`TASTE`) the import — each anime rated outside the natural history,
against what had aired by the day it was rated — pool into one O and E under `RECENCY`'s
weights, with one shrinkage (`_Tally`): each window counts by its own evidence and nothing is
shrunk twice.

**The factors run in `ORDER`, each one's E under the ones before it**, so each carries only
what they leave unexplained. A factor reads only the candidates it applies to and is ×1 on the
rest. A factor with a population prior (`*_PRIOR`) starts from it (`KAPPA_STRUCT`); every other
factor starts neutral (`KAPPA_TASTE`). A nested factor's
prior is centred over its parent's candidates so the parent is never counted twice:

- **watchlist**: the anime's best entry — the highest priority, then the latest change — read
  whole: its priority, high to unlisted, as a rate per listed anime so a long low list doesn't
  outweigh a short high one; and among listed anime, its list and the runs since it was listed or
  its priority last raised: a lowered priority or a move to another list keeps the age it had.
  Learned only from `listed_from` on: today's list replayed at a past moment holds only what was
  not picked since, so it would teach that listed means not picked;
- **continuation**: continuing a started anime or starting a fresh one; and among
  continuations, momentum — the runs since the franchise was last watched, read only when its
  next part was already watchable then, since how fast a studio made it is no user's momentum;
- **finale**: the days since the commitment's last finale, dated as
  [Latest aired](search.md#sorting) dates a finish, and undated where that has only a year
  (`_last_finale`). An airing season without an end date is undated too, since the ranking
  guesses no finale (the hero's estimate is display-only). One curve for fresh starts and
  one for continuations, each among its own kind, since a fresh show and a fresh sequel pull
  differently.
  An undated finale, or one more than `AIRING_AHEAD` days ahead (a season still airing), is off
  the clock (`_dated`): both curves read ×1 on it and learn without it, since ratings land at the
  finale, hiding who watched along, and a missing date is a gap in the data. One within those
  days counts as finale day, a pick or a chance alike, since MAL dates the Japanese TV finale and
  streaming often runs about a week ahead; reading fades its lift to ×1 a day past them
  (`_finale_fade`) and takes no timing off it, since a show on TV first has not finished;
- **release**: the years since it started, squared, so recent years blur into one era and only
  the past spreads out; an undated start is off its clock the same way;
- **genre**: per genre; an anime's genres reduce to the mean of their log λ weighted by its
  size, so a neutral genre is silent (`genre_reduce`);
- **galaxy**: the sector, then the region within its sector;
- **length**: the hours picking it commits to; its dueness reads its bucket (`LENGTH_BUCKETS`);
- **site rank and MAL**: the catalogue's Top N% band (`MAL_BANDS`, soft-edged). Site rank is a
  fixed lift (`SITE_RANK`), the same for everyone and centred within fresh starts and within
  continuations, since sequels exist mostly for shows that did well; MAL then learns only the
  user's residual, so a new user gets new-but-not-bad until their own picks take over.

**Taste is for fresh starts** (`FRESH_SIDE`, with the fresh finale curve): release, genre, galaxy
and MAL are learned over fresh starts and read ×1 on a continuation, whose kind was decided when
its first part was started. Length, a `TASTE` facet too, reads every candidate.

**Dueness is timing, apart from taste**: per facet (`DUE`), one curve per user over the runs
since a value was last picked times the user's rate for it, on a log scale, with a `never`
class for the untried. Its E is taken under every factor above, so it holds only the rhythm,
and its prior is flat: no rhythm until the user shows one.

**Fixed bonuses** (`BONUS`) are motivated, not estimated:
- **predicted score**: the mean own percentile of the `KNN` rated anime nearest on the galaxy —
  on a continuation, the user's own score so far — ramping from ×1 at the candidates' median up
  to the cap at the highest candidate's;
- **near a favourite**: among the `FAVOURITE_NEIGHBOURS` candidates nearest an anime the user
  rated at or above the `FAVOURITE` own percentile;
- **hidden gem**: the Hidden gems carousel's own rule, read from its definition so the two
  can't drift.

**The score** sums every log λ, dueness and bonus, so a candidate's chance of being the next
pick is its exp over the sum of all of them.

**The run in progress** takes the user's binge rate — at every natural event that left a next part
watchable, whether they went straight on, under `BINGE_PRIOR` — as its next part's chance of
being next, and its score is set to match.

**The constants are starting points, set by eye on the row**, not fitted: a handful of users'
picks is too little to decide them by.

## Verdicts, the hot tier and reasons

**A verdict** per candidate, by its chance against a random one's, the run in progress set
apart since its fixed chance would deflate every other:
- **recommended**: likelier than a random candidate, with at least one concept lifting it past
  `LINE_FLOOR`; the run in progress always;
- **not recommended**: `NOT_RECOMMENDED` times less likely or more;
- **ranked**: the rest.

**The hot tier.** A hot candidate reads hot for its reasons (`HOT_REASONS`): a season airing, or
one due next season, as [readiness](readiness.md)'s walk finds them (`_hold`). The user's level
(`recommend_hot`) admits some of them, each level a subset of the one before (`admits`): all of
them; those airing with nothing due next season; those whose latest airing finale is within 7, 3
or 1 days (`FINALE_WITHIN`), an undated one never and a passed one always; none. What it holds
back ranks by score after all the rest (`Tile.held`) and never reaches the Home row or the
`recommended` filter. The latest airing finale is over the airing media holding it hot:
[readiness](readiness.md#the-verdict)'s B1 over the selection and, when the franchise holds it,
B2's.

**Nothing caps the order**: a user who picks mostly from their list gets a row mostly of their
list. Exploring is the priors' and the `never` classes' work.

**Each tile explains itself in lines**, one per concept (`CONCEPTS`; `CONCEPT` maps the factors
onto them), each with its multiplier and the facts the frontend words:
- up to `LINES` of those past `LINE_FLOOR` either way, largest first, with at least one up and
  one down whenever there are any;
- a concept the same on every candidate is hidden: it explains no tile over another;
- a line names its timing when its dueness alone passes the floor — what was picked, how many
  anime ago, and that dueness's own multiplier — so a timing effect never reads as taste;
- the run in progress reads its binge rate.

**Each line carries its family** (`FAMILY`), the kind of reason it is, which the tile's dot is
drawn in. The heading is the strongest line of the family whose lines lift the tile most
(`_heading`), so it is always a line shown, and on a recommended tile it names the dot's largest
wedge. It is stored for the [exposure log](#the-exposure-log), not served: the frontend draws the
dot from the lines.

**A line holds ids where a name can change** — the list, the galaxy groups, the favourite — so
neither a rename nor the reader's title language needs a recompute; serving reads them into names.

## The watchlist's history

`watchlist_events` records every entry added, changed (its priority or list) or removed: the
entry's state after the event, and for a removal the state it removed. A row trigger on
`watchlist` writes it, its function defined in a migration (`rules/database.md`), so no write
path can skip it; the service turns it into the listing stretches the watchlist factors read
(`listings_from_log`).

**It merges churn.** A write within a day of the entry's last event folds into that
event — dated at the write, as the change from the state before it, unless it stays an add,
which keeps its listing's date — or deletes it when the
entry is back where it was. A toggle or a priority changed and changed back leaves nothing, and
churn leaves at most one row per entry. A rating or watch of the media from three hours before
the event a write would fold into keeps both: a watch and the removal it caused belong together,
and one older belongs to neither. A relisting after the window is an event of its own.

**The log is whole only from `listed_from`**, its first rows' `created_at`: it starts from the
entries listed then, each as found, so one listed and removed earlier is absent.

## The settings' history

`user_settings_events` records every setting a user reached: the `user_settings` column, its
value and when. A row trigger on `user_settings` writes it, its function defined in a migration
(`rules/database.md`), logging each column a write changes, so a setting added later is logged
with no change to the trigger. It starts from every user's settings as found.

**`recommend_hot` is logged exactly**, every change however soon, since what the row could show
depends on it at each moment. **Any other setting keeps its final choice**: a change within a day
of that setting's latest event folds into it, dated at the change, or deletes it when the setting
is back where it was, so trying themes on leaves the one kept.

## Serving

Each user's ranking is stored whole (`recommendations`) — every candidate's rank, verdict,
tier, reasons it reads hot, heading and lines — beside the key of everything it was computed from
(`recommendation_state`): the user's ratings', watch-status and watchlist log events' count,
latest change and the sum of their media's anime ids (a merge or split moves media between anime
without touching those rows; a rewatch moves only the watch-status log), the map's stars — a
refit replaces every one — the recommender settings, `recommender_compute.version()` and the UTC
date. A watchlist note edit touches none of them; a rating's note edit moves its latest change,
so the ranking recomputes, resuming at now. The key hashes them in two halves: the user's own
(the counts, the latest changes and the settings), then the rest.

**Home's recommendation row is a search over the ranking**, seeded as a carousel
([browse](browse.md)): its Recommended anime outside the hot tier, in order, the first `ROW`
of them on Home.

**The anime page reads it too**, for one anime's dot: it recomputes a stale ranking but logs no
row as seen, since it shows one anime rather than the row. An anime the ranking leaves out is told
why, by the first of the [candidate](#candidates) rules it fails: off the map, no aired main-story
media, listed with nothing to start yet, finished, dropped; anything else waits on more to air.

**It recomputes on read.** A search that reads the ranking — the `for_you` sort or the
`recommended` filter ([search](search.md#personal-filters-and-sort)) — compares the key first;
when it changed, it takes a lock on the user's state row, checks again, computes in a thread,
replaces the rows and commits. A second request arriving meanwhile waits on the lock and finds
the ranking fresh. A recompute that fails is rolled back, and the stored ranking serves as a failed
nightly replay leaves it; the next read tries again. Recomputes share one catalogue, the nightly
refresh's included, rebuilt once a write to a table it is built from moves
`RecommendationDAO.catalogue_key`; they share the recommender's CPU threads too
(`recommender_service._cpu`), so a burst queues.

**A recompute resumes from the past the last one kept** (`recommendation_resume`): each past
run's estimates read only what came before it, so the replay starts at the first run an edit
reaches, or at now when nothing changed, as far back as `RECENT_RUNS[1]` runs. An edit further
back replays in full, as do another `version()`, a change to what the kept past is shaped by
(`_shape`) and an empty one, as a [restore](backups.md#creating-a-dump) leaves it; a full replay
is a resume from nothing, so the two rank exactly alike. Past moments keep the candidates the
replay that kept them saw, until a full replay.

## The exposure log

**The row's exposure is logged as stretches** (`recommendation_exposure`), by the first read of
each new ranking by the row's own search (`recommender_service.is_row`), on Home or wherever the
same search runs, against the row last logged: an anime entering the row opens one under its
heading's concept, staying there extends it — its `last_seen_at` and best position in the row —
and leaving it closes it. A ranking nobody reads logs nothing, the nightly refresh's included, and
neither does any other search reading it, since it shows something other than the row. So the log
grows with turnover, not with reads or nights, and keeps what was shown and not picked beside what
was.

## The hot log

**What each stored ranking read hot is logged as stretches** (`recommendation_hot`), whatever
the user's hot level, each with its reasons and its latest airing finale: every ranking stored, on
a read or by the nightly refresh, opens one for an anime that turns hot, closes those it no longer
reads hot, and closes and reopens one whose reasons or finale changed, so it keeps what the app
believed at each moment, which air dates cannot give back.

## The nightly refresh

**Every night each ranking is replayed in full** (`recommender_refresh`,
[scheduled](jobs.md#scheduling) with the night's other jobs), so a kept past lags the catalogue
by a day at most and the day's first read finds its ranking fresh. One is queued at most: the
nightly schedule skips it while one waits or runs, and `POST /admin/jobs/schedule-recommender`,
which queues one on its own, answers 409. A user whose replay fails is
rolled back and keeps the ranking they had; one whose audit fails keeps the new one, already
committed. Either is recorded on the job by uuid, and two failing in a row stop the job, since
that points at something broken for everyone rather than at one user's data. A user who deleted
their account since the job listed them is skipped and left out of its counts. A restore while it
runs stops it too (`recommender_refresh_dispatcher` says why).

### The audit

The audit (`recommender_audit`) goes into the refresh's job summary, which the admin Overview and
the job's page show ([USER_FLOWS](../../phsar/frontend/USER_FLOWS.md) §12.1b, §12.1d).

**Drift** compares each ranking with the one it replaces: the anime new to the Home row, the
verdicts changed among anime in both rankings and the rank-biased overlap of the two orders
(`RBO_P`). Quiet users, whose key's own half is unchanged, are kept apart from active ones; a user
with no earlier own half to compare against counts as unknown.

**The priors check** covers each class of every factor with a population prior:
- the prior that users shrink toward, weighted by each user's evidence, beside the constant as
  written (a sloped band's two ends);
- the users' recency-weighted picks over expected, pooled and as the range of each user's own,
  both over the users whose prior predicts `PREDICTED` picks or more in the class, since a lighter
  user's ratio reads ×0 without a pick and ×100 with one.

The [binge rate](#the-ranking) is checked against `BINGE_PRIOR`'s mean the same way, unweighted.

**Watch-through** reads the exposure log, the hot log and the settings' history. A natural pick's
window runs from the user's previous natural event to the pick's own first, the time it was chosen
in. The pick counts as the row's when one of its anime's stretches reaches into that window, at the
best place among them and under that stretch's heading. A run made only of shows finished there and
started before it resumes them and is no pick. One made only of rewatches is a pick only when the
row could have offered it: its anime listed then, or with story left (`offerable`). A pick the row
didn't show is no pick either when its anime read hot then for reasons and a finale the user's
level at the time didn't admit (`admits`): the row left it out. Picks count from when the exposure
log and the settings' history both run, the later start, so every pick is judged by the same rule.
The summary counts the picks and the ones offered, by place on the row (`POSITIONS`) and by
heading family.

---

**Why it is this way**
- [Recommender](../../compound-docs/2026-11-12-v0.16.6-recommender.md): the pooled logit that
  failed, and the rework to per-user estimates — every structural choice and what lost
- [Recommender study](../../compound-docs/2026-11-12-v0.16.6-recommender-study.md): the
  measurements behind them — the watchlist rebuilt from the backups, the logit's fits, the
  per-user model's replays, and each constant's tuning
- [Small fixes v2](../../compound-docs/2026-12-22-v0.16.9-small-fixes.md): why the hot tier has levels, and why the week before a finale counts as finale day
