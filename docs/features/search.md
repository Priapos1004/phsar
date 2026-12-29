# Search

Title, description and note search over the catalogue, filtered, at two grains:
**media** (one entry) and **anime** (a franchise, aggregated from its media).

**Code**: `services/vector_embedding_service.py` (embeddings) →
`services/media_search_service.py` / `services/anime_search_service.py` (queries) →
`daos/search_filters.py` (shared filter/order helpers; the notes passes in `daos/rating_dao.py`) →
`services/filter_service.py` (facet values).

## Embeddings

Model is `intfloat/multilingual-e5-small` at one pinned commit (`MODEL_REVISION`), stored in
pgvector. Searches read
the `description` and `rating_notes` embeddings. A description embedding encodes the
row's titles together with its description, so a title change regenerates it. Titles
have no embedding of their own: title search matches literally (below). Changing the
model, or capping its input below the 512 tokens the constants are calibrated at,
re-tunes every constant calibrated on it, each marked "re-measure on a model change".
The stored vectors follow by themselves: each boot, and each restore, re-encodes one
stored row, and a mismatch re-embeds the catalogue (`sync_vectors_and_map`) — a model
change needs no migration, so a dump of the old model's vectors stays restorable. A change that
leaves that one row alone goes unseen (`embeddings_are_stale` says when). The pass
runs beside live writes: a row deleted or re-encoded meanwhile is skipped rather than
ending it (`_reembed`), and a note saved meanwhile keeps its own vector (`_reembed_note`).

**Everything is case-folded before encoding.** The model is *cased*, so the same
text in different capitalisation produces materially different vectors — enough
that capitalising a query reorders the results and can bury the intended show.
`_fold` is the single chokepoint every embedding passes through, queries and
stored documents alike — `generate_query_embedding` and `generate_embedding` are
siblings over `_run_encode`, not one calling the other — so folding there keeps
both in one case space.

**A query and the text it should find carry different prefixes.** The model is trained
asymmetrically: `generate_query_embedding` encodes `query: …`, `generate_embedding`
`passage: …` — descriptions and notes alike, so merge detection compares two passages.
A dropped or swapped prefix still returns vectors, only worse-ranked ones, so nothing
downstream would notice it.

**Queries are memoized; document text is not.** `generate_query_embedding` wraps a
256-entry LRU over the folded text (~30 ms per encode, ~0.1 ms on a hit, ~4 MB at
capacity); `generate_embedding` stays uncached.

The split is the design, not a tuning detail: the two populations have opposite
reuse profiles. Queries repeat; a document string is encoded once and never again,
so a sweep or a full re-embed inserts thousands of keys that can never be hit. One
shared cache would therefore be fully evicted after every nightly sweep —
cold exactly when the query cache was measured to matter.

`_encode` returns a **tuple**, copied into a fresh list per call: the memoized
value is shared by every caller of a key and callers assign it straight onto ORM
attributes, so returning the cached object would hand out a shared mutable with no
owner. Pinned by `test_cache_hits_do_not_alias_the_returned_list`; the shared fold
and each path's prefix are pinned by
`test_queries_and_documents_carry_their_own_prefix`.

## Title search

**A title query is a filter, not a ranking.** A row matches when one of its title
variants — romaji, English, Japanese, or a synonym (`other_names`) — contains the
query or fuzzy-matches it; everything else is left out. At the anime grain the
variants are the anime's own plus every one of its media's, so a side story's title
finds the franchise. `title_match_score` is the one definition every title search shares.

A **substring** hit (`ilike`) outranks any fuzzy hit. The **fuzzy** tier must stay
pg_trgm `word_similarity` and not plain `similarity`, which penalises the length
mismatch between a short query and a long title and buries the partial match. It tries
`TITLE_MATCH_THRESHOLDS` strictest first, moving on only when the stricter matches
nothing; their calibration sits beside them.

**The anime grain matches in HAVING**, as `GREATEST(anime variants, MAX(media
variants))` after grouping — a title query is a filter, so the
[Anime-view filters](#anime-view-filters) invariant binds it. Pinned by
`test_media_title_reaches_its_anime`.

## Description search

**Literal hits first, semantic neighbours after, down to a cutoff.** A media is a
literal hit when every query word starts a word of its titles or description — the
text its description embedding encodes, so both tiers judge the same media. A word
*start* (`\m`): a prefix, never an infix. Each tier is ordered nearest first;
`match_passes` is the one ranker every literal-first search shares ([notes](#notes-search) too).

**The cutoff is relative to the query**: a semantic hit must sit `SEMANTIC_MARGIN`
below the catalogue's mean distance to that query. A fixed distance cannot serve both
ends — a short name sits close to every description, a sentence far from all of
them. The mean runs over the whole catalogue, unfiltered, so no filter moves it. A
media with an empty description is never a semantic hit: its vector encodes the title
alone, and such vectors sit near every short query.

**When nothing matches at all, it retries once, typo-tolerant**: every word
`word_similarity`-matched at the strict title threshold. That reaches a typo at the
end of a word, not a swap mid-word.

**Both retries count what the filters leave**: a filter that excludes every strict
match lets the looser matches through.

**The anime grain decides in HAVING**, for the title match's reason: a literal hit on
any media makes the anime one, and the semantic test averages its media's distances —
an aggregate that must ignore group size, since `SUM` would rank a franchise worse for
having more entries. Pinned by `test_description_literal_hit_on_a_side_story_reaches_its_anime`.

## Notes search

**The description tiers over the caller's own notes.** A literal hit is a note holding
every query word as a word start — the note is all its embedding encodes — and semantic
hits follow down to `SEMANTIC_MARGIN` below the mean distance over **the caller's own
notes**, the population searched. Notes are short, so their mean sits nearer a query
than the catalogue's does, which would admit dozens of loose matches. With only a few
notes the mean sits near each one's own distance, so the semantic tier all but closes and
the search is literal. The typo retry runs as for descriptions.

**The anime grain takes its nearest note** (MIN), not description's average: an anime's
notes are about different entries, so an unrelated second note must not sink the one
that matches. An anime matches exactly when one of its media does at the media grain.
Decided in HAVING, for the title match's reason. Pinned by
`test_notes_anime_grain_matches_on_its_nearest_note`.

**Each hit quotes the note that matched** (`matched_note`), filled after the query over
the page of hits: a media its own note, an anime the best of its media's
(`rating_dao.best_note_by_anime_id`).

## Anime-view filters

**A filter selects which anime; it never rescopes the aggregates.**
`apply_anime_pre_filters` emits `Anime.id IN (SELECT media.anime_id WHERE …)` — one
subquery, so the studios count only on media the other conditions match ("studio X +
type TV" means one media is a TV by X) — rather than filtering the grouped rows.

Those grouped rows also feed `avg_score`, `avg_scored_by`, `total_episodes`,
`media_count` and every HAVING filter. Narrowing them would make the displayed
score depend on which media the filter kept: an anime credited to a studio only
through a side story (relation weight 0) would rank on an empty main set while its
card shows the mean over all its main media. The invariant is that the shown score
and the ordering derived from it are filter-independent — pinned by
`test_studio_filter_does_not_rescope_score_or_ordering`. The card refetches
unfiltered, so only the SQL side could ever drift.

Some filters must mirror the card's own derivation rather than testing per-media:
`age_rating` filters against `MAX(age_rating_numeric)`, `airing_status` against what
the card shows: Currently Airing when any media airs, Finished when none airs and one
finished, Not yet aired when any is still to air (the card's own Not yet aired or its
upcoming flag). The chosen statuses are ORed, so an airing anime with a sequel announced
passes either. Otherwise an anime with one finished side story surfaces under
"Finished" while its card reads "Currently Airing".

**Main story or all.** `airing_scope` (default all) reads those statuses off the main
story alone under main, so a side story still airing keeps no finished season out of
"Finished Airing", and an announced OVA puts no anime under Not yet aired; Fresh out of
the oven asks this way. The media grain has one status and ignores it.

**Genres are groups.** `genres` holds groups joined by any (the default) or all. A
group needs any or all of its included genres, and not any of its excluded ones — or,
under `exclude_mode` all, not every one. Why one level of groups is enough, and why all
stays, is `GenreFilter`'s docstring; the cap is `MAX_GENRE_GROUPS`. The search takes it
as one JSON param, the token and a carousel as the same object.

**Genre majority is a separate condition.** A genre counts for an anime when a
majority of its media carry it (`count * 2 > total`, the same threshold that populates
the dropdown), so excluding one is its exact complement: "without Ecchi" drops an anime
whose card shows Ecchi. It stays **one non-correlated pass** — `_genre_match`'s
docstring gives the shape, why a per-genre subquery is ruled out, and the outer join a
Without-only search needs. The denominator is the anime's **full** media count, so a stacked studio filter can't
shrink it. The media grain tests the media's own genres.

**Any or all studios.** `studio_mode` (default any) chooses whether a row needs one
selected studio or every one. An anime's studios are the union over the media the
categorical filters match, coupled as above.

**Top N% is the badge.** Both badges and the `top_percent` filter read one ranking,
`top_percent_ranking`, so N keeps exactly the rows whose badge reads N% or better;
its docstring gives the population, `top_percent_of`'s the rounding.

**With sequels counts main-story entries.** `with_sequels` keeps the anime with more than
one [main-story](#anime-score-is-main-story-only) entry, a second cour MAL lists on its own
included, or those with at most one; a media goes with its anime. It reads no status, so it
combines with the airing status. With Not yet aired under main it keeps the continuations
(`CONTINUATIONS`), which Browse's continuation rows ask for, and with one
entry the new announcements. An unaired entry can't anchor a franchise
([relations](relations.md)), so an anime holding a continuation has aired, unless it was
announced as two main entries at once.

**Every match, by uuid.** `GET /search/anime/uuids` runs the anime search's own filter phase
(`anime_dao._filtered_anime`, scoped by `_personal_anime_scope`), so its set is the one
`/search/anime` would list; the [galaxy map](galaxy.md#the-tab) lights it.

**Every match, ranked.** `GET /search/anime/ranks` runs the same phase and gives each anime a
sort has a value for its Top N% by it, by the badge's rule (`top_percent_of` over `sort_key`, in
the sort's own direction); an anime with no value is left out rather than ranked last. The
galaxy map's rankings it doesn't already hold colour by it.

## Anime score is main-story only

`avg_score` / `avg_scored_by` are relation-weighted means over
`RELATION_SCORE_WEIGHTS` — Main and AlternativeVersion count 1, SideStory and
Summary count 0 — i.e. the same anchor set the spoiler frontier uses.

The Python computation in `_compute_anime_aggregates` is the twin of the SQL
`weighted_mean_score_expr` / `weighted_mean_votes_expr`, which every anime-grain
query reads the score through. Keeping them in step is what stops
the displayed number, the ranking and the "Top N%" pill from drifting apart.

`total_episodes`, `total_watch_time`, `media_count` and genre majority stay over
**all** media.

## Sorting

**A query decides which rows match; the sort decides their order.** Every query
keeps its match set (every pass's restriction, the
strict-then-loose retry), and `sort` only replaces the ORDER BY. `relevance`, the
default, is the query's own match order, and top rated in its default direction without a
query. It and every other key the menu offers no direction for order one way whatever
`sort_dir` says (`media_filter_schema.UNDIRECTED_SORTS`, pinned against the menu's own list):
a shuffle or a ranking reversed is no order anyone wants, and the
[exposure log](recommender.md#the-exposure-log) reads the row's own search as the row in rank
order. `limit` runs 1–1000,
default 50.

`sort_order` is the one implementation at both grains, and its docstring gives the
tiebreak. At the anime grain, the keys built on score or votes read the aggregates its
card shows ([main story only](#anime-score-is-main-story-only)); a key computed over
the anime's media says so below; the rest read the anime's own row.

**Release is one timeline.** An anime sits at its next announced season, else at
`TBA_SEASON_KEY` if it has an announcement without even a year, else at its latest aired
season, all read from its main-story media (`MAIN_STORY_RELATIONS`) alone: a recap or
OVA neither announces a franchise nor makes it fresh. A media sits at its own
season, side stories included, or at TBA while announced without a year. A year without a
season sits where [the shared order](#ordering-media-within-an-anime) puts it. TBA
follows every year, so ascending runs oldest → announced → TBA, and descending
the reverse. A row with no year comes last either way. A media still "Not yet aired"
after its season has passed sorts at that past season.

**Latest aired says how fresh; release says what comes next.** Its key is one date. An
anime sits at the later of the day its main story last finished — an entry's `aired_to`,
else its `aired_from`, the same day for a one-episode entry and the start of a series MAL
gave no end (`FINISHED_ON`) — and the `aired_to` of a main entry airing now, a finale still to come
included; else at today while it airs, else at its closest announced season's first day
(January, April, July or October 1st), else TBA, after every date. A year alone stands for its
December 31st, whether an announcement's or a finish's, though a finish never sits past
today. A finish has only a year (`FINISHED_IN`) where MAL gives its end as one, even beside a
premiere it dates, or gives no more than the premiere's year. It counts only when it is later
than the year of every date above, so a date wins within its year. So announcements count
only for an anime with nothing aired, a season airing without an end date, or with only its
year, leaves the anime
at its last finished one, and a status MAL hasn't caught up on, with a passed `aired_to`,
can't pull an anime below a later finish. A tie at a date goes to `sort_order`'s
tiebreak. An announcement whose
season has begun sits below the rows airing at today. A media sits at its own place by the same
steps, side stories included. Release stays beside it: holding a
continuation at its last finish, latest aired can't give the continuations
([with sequels](#anime-view-filters)) their soonest-first order. Latest aired descends by
default.

**Title sorts in the user's name language**, through `display_title`. **Random is
daily**: md5 of the row's uuid and the UTC date, so every viewer gets the same order
that day. **Your rating** is the mean of the caller's ratings over the anime's rated
media, whatever their status — the `/ratings` page's mean — or the media's own rating;
unrated rows come last.

**Newest announcement says when the next part became known here**: an anime sits at the
moment its newest-added announced main-story entry joined the library, a media at its own
when it is one, and the rest come last. A sequel is a new media under an old anime, so
newest added — the anime's own `created_at` — can't surface it.

**A result carries what its sort orders by**, where no other field does: the "Top N%"
badge under top rated (relevance without a query included), the season a row sits at
under release, `finale_on` and `airing_now` (`finale_year` for a finish known only by its
year, else its announcement's season) under latest
aired, the announcement's date and media type under newest
announcement, the caller's rating under your rating.
`filter_service.sort_values` reads it after the search, over the page of hits, from the
definitions the ORDER BY uses, so the value shown is the one ordered by. Newest added
needs no fill: every result carries `added_at`. Beside an announced type an anime also
carries its main story's type counts (`main_story_types`, from the media the search
already loaded), which the tile measures the announcement against: an announcement is
always main story, so side stories would skew the comparison.

## Personal filters and sort

**Every input scoped to the caller reads the caller's own data, and
`daos/search_filters.py` still knows nothing about a user** — the anime query's GROUP BY
and the [Anime-view filters](#anime-view-filters) invariant depend on that. The service
resolves the personal filters to ids (`filter_service.personal_scope`) and the DAOs select rows
by them, `IN` / `NOT IN` on the primary key, so the grouped media and every aggregate stay
whole. `your_rating` reaches `sort_order` as a key the DAO builds over its own outer join
onto the caller's ratings, `for_you` as one over their stored ranking
(`recommendation_dao.recommendation_of`), and notes search matches over the ratings join
(`rating_dao.note_passes`). Pinned by `test_personal_filters_and_sort_do_not_rescope_the_aggregates`.

- **States are a union.** The anime grain takes the [rated states](ratings.md#rated-state-and-coverage);
  the media grain its own rating's watch status, or `none`. A state of the other grain is
  a 400.
- **An anime is watchlisted when any of its media is**, as its bookmark shows.
- **Your score is [Your rating](#sorting)** (`your_rating_key`), and `your_top_percent` ranks
  it among the caller's rated rows by the badge's rule (`rating_dao.own_score_ranking`). The
  rows they pass are an include (`personal_scope`'s `scored`), so an unrated row never
  passes, even with `rated` taking `none`.
- **For you is the caller's [ranking](recommender.md#serving)**: an anime at its rank, a media
  at its anime's, one anime's media in watching order (`recommendation_dao.for_you_key`, the
  SQL form of [`chronological_media_key`](#ordering-media-within-an-anime)), unranked rows last
  in the sort's own tiebreak. It always ascends ([Sorting](#sorting)). A result carries its
  `recommendation`
  ([recommender](recommender.md#verdicts-the-hot-tier-and-reasons),
  `schemas/recommendation_schema.py`). `recommended` keeps the Recommended verdict outside the
  [hot tier](recommender.md#verdicts-the-hot-tier-and-reasons) or, false, the rest; a media is
  held when its anime is.
- **They narrow the spoiler scope, never replace it**: in hide mode the media grain
  starts from the visible set.
- **A guest gets 403** for any of them, `watchlisted=false` and the notes mode without a
  query included: a read scoped to the caller (`rules/backend.md`, Roles).

Media-view results also carry `is_rated` (`MediaSearchResult`), filled after the query
from one indexed lookup over the page of hits. The anime grain's counterpart is the
rated state from `/ratings/coverage`, which the client indexes by anime uuid.

## Ordering media within an anime

`filter_service.chronological_media_key(season_year, season_name, mal_id)` is the
project-wide sort key. The backend spoiler-frontier walk, the anime-detail media
table and timeline, and the related-media carousel all call it, so the order in
the carousel matches the table matches what the frontier walks. Diverging keys
would be a silent UX bug. A year without a season comes after that year's seasons, and no
year at all last; `TIMELINE_KEY` is the SQL twin and `timelineKey` (`getSeason.ts`) the
client's.

The client-side frontier walk is the one sanctioned divergence — see
[spoilers.md](spoilers.md).

---

**Why it is this way**
- [Anime score over the main story](../../compound-docs/2026-07-19-anime-score-main-only.md) — the prod-data study behind the weights
- [Further QoL](../../compound-docs/2026-06-22-v0.14.11-further-qol.md) — the badge's rank-based rounding
- [Quality-of-life upgrades](../../compound-docs/2026-07-27-v0.15.3-quality-of-life.md) — filters no longer rescoping the score
- [Efficiency improvements](../../compound-docs/2026-08-06-v0.15.4-efficiency-improvements.md) — the aggregate-in-ORDER-BY change and query memoization
- [Search rework](../../compound-docs/2026-10-07-v0.16.0-search-rework.md) — the studies and problem cases behind the v0.16.0 search changes
- [Search UI](../../compound-docs/2026-10-09-v0.16.1-search-ui.md) — the notes cutoff study and why the anime grain takes the nearest note
- [Galaxy](../../compound-docs/2026-10-30-v0.16.5-galaxy.md) — why the model is multilingual-e5-small, and the margin re-measured on it
- [Small fixes](../../compound-docs/2026-12-12-v0.16.8-small-fixes.md) — why latest aired orders by the day a main story finished
- [Small fixes v2](../../compound-docs/2026-12-22-v0.16.9-small-fixes.md) — why the airing status takes a main-story scope, why With sequels is a filter of its own, and why Latest aired places an airing season at its finale
