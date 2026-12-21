# Compound-docs index

**These record why something changed** — the decision, what was tried, what failed.
They are dated and frozen: a claim here was true when written and may since have been
superseded. For how a subsystem works **today**, read `docs/features/` instead.

`/update-docs` owns this index.

## By subsystem

Docs whose filename carries no version are the easiest to miss, so they are listed
first within their subsystem.

**Scraping** — [scraper quirks & field notes](2026-05-11-jikan-scraper-quirks.md) (upstream data oddities; written against **Jikan v4**, so its endpoints, its rate-limit reasoning and the since-removed `Crossover` relation are historical — the data quirks still hold) · [MAL API v2 migration](2026-07-18-v0.14.14-mal-api-migration.md) (endpoint/field mapping, substance-gate waivers, the empty-relation-cache regression) · [quality-of-life upgrades](2026-08-29-v0.15.5-quality-of-life.md) (why air dates are `Date` and render unconverted, and what MAL does and doesn't publish about broadcast time) · [original source](2026-10-05-v0.15.7-original-source.md) (why source and age rating are native enums, and why an unmapped MAL code is stored empty and reported per media)

**Relations** — [classifier redesign](2026-05-16-v0.14.1-search-and-data-fixes.md) (the two-pass design) · [split candidates](2026-05-18-v0.14.2-split-candidates.md) (third pass, TERMINAL edge capture) · [merge-candidate fix](2026-06-11-v0.14.4-merge-candidates-fix.md)

**Search & scoring** — [little fixes](2026-03-31-little-fixes.md) (Argon2 rehash-on-login, `fsk`→`age_rating`, `anime_season` split into enum + year, hentai filtering, search-UX fixes) · [anime score over the main story only](2026-07-19-anime-score-main-only.md) (the prod-data study behind the relation weights) · [anime search & detail pages](2026-04-09-v0.11.0-anime-search-pages.md) · [original source](2026-10-05-v0.15.7-original-source.md) (why the anime-level source filter is any-media, and why names list most frequent first) · [search engine rework](2026-10-07-v0.16.0-search-rework.md) (why a title query is a trigram filter with an empty-only retry, why the description cutoff is relative to the query, why every query sorts, and why the title embeddings went) · [search UI](2026-10-09-v0.16.1-search-ui.md) (why the mode is a switch and the sort sits outside the filter sheet, why notes match on their nearest note and cut against the caller's own mean, and the bits-ui slider and select traps) · [browse + news](2026-10-10-v0.16.2-browse.md) (why the sort value is filled after the search from the ORDER BY's own keys) · [home + discover](2026-10-12-v0.16.3-home-and-discover.md) (why every embedding encode is serialised) · [responsive pass, touch, genre groups](2026-10-23-v0.16.4-responsive-pass.md) (why genre filters are one level of groups joined by one switch, why they warn rather than simplify, and why NOT is the complement of the majority rule) · [galaxy + e5 search](2026-10-30-v0.16.5-galaxy.md) (why search moved to multilingual-e5-small, the calibration behind its margin and `DESC_THRESHOLD`, and why a restore re-checks the stored vectors) · [small fixes](2026-12-12-v0.16.8-small-fixes.md) (why Latest aired orders by the day a main story finished, and why a tile's words stay the frontend's)

**Browse** — [browse + news](2026-10-10-v0.16.2-browse.md) (why filter-set overrides are `on` / `off` lists, why the seeder syncs links in place, the studies behind the News lineup and the type badge, why see-all is two routes) · [home + discover](2026-10-12-v0.16.3-home-and-discover.md) (why a carousel names its page, why Home's rows clear on a catalogue change rather than on navigation, why Discover's bag moves per spin and keeps the day's mood, why a thin row widens once, why the reveal is Canvas 2D) · [responsive pass, touch, genre groups](2026-10-23-v0.16.4-responsive-pass.md) (the overlap study behind Discover's genre exclusions, and why a cached media search drops on every write)

**Galaxy** — [galaxy names](2026-11-07-galaxy-names.md) (why the first prod fit's hand names were chosen; the names in use and the rules for them are the `galaxy-names` skill's) · [galaxy + e5 search](2026-10-30-v0.16.5-galaxy.md) (why one star per anime fitted on finished, scored anime, why a missing value counts as unknown, why between is the outlier score's tail, why refits start warm and names carry by members, why the era has no ceiling) · [small fixes](2026-12-12-v0.16.8-small-fixes.md) (why the deepest zoom lerps back rather than taking ECharts' clamp, and why ranking is a ranks route rather than sorted uuids)

**Recommender** — [recommender study](2026-11-12-v0.16.6-recommender-study.md) (what two users' history measured: imports, taste vs the next pick, the logit's bake-off and fits, freshness, commitment size, the per-user model's replays, and what each constant was tuned against) · [recommender](2026-11-12-v0.16.6-recommender.md) (why per-user observed-over-expected estimates replaced a pooled logit, why the ranking is stored and recomputed on read from a kept past, why reasons are facts and timing a note of its own, and why the nightly refresh writes the audit)

**Jobs & sweeps** — [content pipeline](2026-05-09-v0.14.0-content-pipeline.md) (the original worker and BFS, the duplicate detector, the maintenance-window foundation — the largest single record) · [sweep observability](2026-06-15-v0.14.5-sweep-observability.md) (the audit-diff summary) · [media-level sweep](2026-06-17-v0.14.8-media-level-sweep.md) (anime → media selection) · [little fixes](2026-06-17-v0.14.7-little-fixes.md) (failure logging, not-yet-aired relations, spoiler-cache scoping) · [reliability bug-fixes](2026-07-17-v0.14.13-bug-fixes.md) (the outage circuit breaker, the sliding session, the embedding case-fold) · [quality-of-life upgrades](2026-08-29-v0.15.5-quality-of-life.md) (a MAL 404 as loop control, the sibling not-found exceptions) · [galaxy + e5 search](2026-10-30-v0.16.5-galaxy.md) (why the weekly sweep window is three years)

**Backups & deployment** — [deployment & infrastructure](2026-04-19-v0.13.0-deployment.md) (Coolify, images, the original backup design) · [backup retention refinement](2026-06-16-v0.14.6-backup-refinement.md) (the three pools) · [quality-of-life upgrades](2026-07-27-v0.15.3-quality-of-life.md) (backup revision stamping and the composite `status`; the archival cadence as a **per-row window on the long-tail tier**, not a fifth tier; filter/score scoping) · [browse + news](2026-10-10-v0.16.2-browse.md) (the `pg_restore --clean` leftover-table trap, and why a restore re-seeds browse) · [home + discover](2026-10-12-v0.16.3-home-and-discover.md) (why a migration in an rc tag has shipped) · [security & toolchain refresh](2026-12-10-v0.16.7-security.md) (why a frontend image without `node_modules`, why our own database image with an exact pgvector pin, why extensions update before the migrations and skip only an unknown version, and the one-time move of production onto the image) · [small fixes](2026-12-12-v0.16.8-small-fixes.md) (why a restore is one transaction and always lifts its gate, why the content hash leaves out the job log, why a release candidate builds no db image, why row ids moved to the query)

**Performance** — [performance baseline](2026-08-06-performance-baseline.md) (measured at prod catalogue scale; the reference point for **ratios and buffer counts** — it states that wall-clock is not portable across harnesses) · [efficiency improvements](2026-08-06-v0.15.4-efficiency-improvements.md) (applying the baseline's findings: the index/migration hygiene rules, the size-invariant search aggregate, the split embedding caches, and the ordering bug the projections exposed)

**Ratings & watchlist** — [ratings backend](2026-04-04-v0.9.0-ratings-backend.md) · [media detail + rating UI](2026-04-05-v0.10.0-media-detail-rating-ui.md) · [ratings QoL](2026-06-22-v0.14.10-ratings-qol.md) (watch status, watch events) · [further QoL](2026-06-22-v0.14.11-further-qol.md) (detail-page polish: `score_top_percent`, genre tooltips, the rating-consistency helper) · [ratings page](2026-06-23-v0.14.12-ratings-page.md) · [watchlist](2026-07-23-v0.15.0-watchlist.md) · [ratings ↔ watchlist coupling](2026-07-26-v0.15.1-ratings-watchlist-coupling.md) · [shareable cards](2026-07-26-v0.15.2-shareable-rating-cards.md) · [quality-of-life upgrades](2026-08-29-v0.15.5-quality-of-life.md) (why readiness reads the season rather than the air date, why its standalone threshold is per media, why the verdict is computed on the client and scoped to the selected lists, and why a watchtime sums the selection where readiness takes a maximum) · [tests, CI, typing, rated coverage](2026-09-19-v0.15.6-test-and-ci-setup.md) (why rated coverage's tier is server-side and its store lazy, and why the bulk note target is picked over the request's selection) · [search engine rework](2026-10-07-v0.16.0-search-rework.md) (why the personal search filters resolve to ids, and why a rated state from the other grain is a 400) · [search UI](2026-10-09-v0.16.1-search-ui.md) (why notes search moved into the catalogue searches and `/search/ratings` went) · [galaxy + e5 search](2026-10-30-v0.16.5-galaxy.md) (why the coverage tier moved to the frontend, and why the own-score filter reads the plain mean) · [recommender](2026-11-12-v0.16.6-recommender.md) (why the watchlist's history is a trigger-written log that merges churn, and why a fold keeps an add's listing time) · [small fixes](2026-12-12-v0.16.8-small-fixes.md) (why a bookmark's added date comes from the event log)

**Repo & tooling** — [Claude Code setup restructure](2026-08-11-claude-setup-restructure.md) (why the review pipeline is a hook rather than guidance, why the gate verifies a union instead of detecting commit shapes, and what it still cannot see) · [frontend docs restructure](2026-08-12-frontend-docs-restructure.md) (why deletion beat relocation, why homes must exist before facts are cut, and how a green test hid an incomplete table) · [tests, CI, typing, rated coverage](2026-09-19-v0.15.6-test-and-ci-setup.md) (why no CI result had ever gated a merge, why a push is scoped and a PR whole, why the `Mapped[]` transform was scripted and which mypy strictness flag pays, why a repo-root uv venv, why commits sit on the `ask` list) · [original source](2026-10-05-v0.15.7-original-source.md) (why `alembic check` compares enum labels, and why through a comparator rather than a CI script) · [recommender](2026-11-12-v0.16.6-recommender.md) (why the backend suite runs on its own database built from the migrations, and why `/ship` became `/ship-block`) · [security & toolchain refresh](2026-12-10-v0.16.7-security.md) (why hashed uv locks and which uv settings live where; how fast to scan, patch and update, with the 2026 exploitation data behind root `CLAUDE.md`'s deadlines; why exceptions are per finding; why the scan badge follows scheduled runs) · [small fixes](2026-12-12-v0.16.8-small-fixes.md) (why `/ship-block` has a behaviour reviewer and reviews code before docs, why `nodb` tests run before every commit, why the browser floor is `build.target`, why the lock hold sits on the compile command)

**Spoilers** — [user settings, themes, admin](2026-04-11-v0.12.0-user-settings-profile.md) (where the spoiler frontier, the three levels and the `user_visible_media` cache are designed, alongside the settings and theme system)

**Admin & UI** — [v0.8.0](2026-04-01-v0.8.0.md) (shadcn-svelte migration, Svelte 5 runes, theme system) · [ECharts in SvelteKit + Svelte 5](2026-04-06-echarts-integration.md) (SSR crash on static import, Vite browser conditions, container sizing) · [admin page rework](2026-05-26-v0.14.3-admin-page-rework.md) · [cleanup sweep](2026-06-18-v0.14.9-cleanup-sweep.md) (themed Tooltip migration, curation history, the v6 probe-attach audit) · [quality-of-life upgrades](2026-08-29-v0.15.5-quality-of-life.md) (why entries leaving the catalogue go through a queue rather than an auto-delete, why its audit row must not suppress rediscovery, and why job-detail changes rank by a medal table) · [home + discover](2026-10-12-v0.16.3-home-and-discover.md) (why `resolve.conditions` applies only under Vitest, and canvas's ignored out-of-range `globalAlpha`) · [responsive pass, touch, genre groups](2026-10-23-v0.16.4-responsive-pass.md) (why long words break globally, why tables scroll and charts don't, why only plain-text tooltips open on a tap, and the bits-ui focus-scope jump) · [galaxy + e5 search](2026-10-30-v0.16.5-galaxy.md) (the ECharts label, symbol and dataZoom traps, and why an inert control dims and loses hover from `app.css`) · [small fixes](2026-12-12-v0.16.8-small-fixes.md) (why reads time out and every poll goes through one helper, why the can't-reach banner reads its cause off the signal, why a readable 500 needs a second `ServerErrorMiddleware`, why confirms are two tiers drawn by shared components, and when a tooltip stays open over a click)

## Chronological

| Date | Doc |
|---|---|
| 2026-03-31 | [little fixes](2026-03-31-little-fixes.md) |
| 2026-04-01 | [v0.8.0](2026-04-01-v0.8.0.md) |
| 2026-04-04 | [v0.9.0 ratings backend](2026-04-04-v0.9.0-ratings-backend.md) |
| 2026-04-05 | [v0.10.0 media detail + rating UI](2026-04-05-v0.10.0-media-detail-rating-ui.md) |
| 2026-04-06 | [ECharts integration](2026-04-06-echarts-integration.md) |
| 2026-04-09 | [v0.11.0 anime search & detail pages](2026-04-09-v0.11.0-anime-search-pages.md) |
| 2026-04-11 | [v0.12.0 user settings, themes, admin](2026-04-11-v0.12.0-user-settings-profile.md) |
| 2026-04-19 | [v0.13.0 deployment & infrastructure](2026-04-19-v0.13.0-deployment.md) |
| 2026-05-09 | [v0.14.0 content pipeline](2026-05-09-v0.14.0-content-pipeline.md) |
| 2026-05-11 | [scraper quirks & field notes](2026-05-11-jikan-scraper-quirks.md) |
| 2026-05-16 | [v0.14.1 search & data fixes](2026-05-16-v0.14.1-search-and-data-fixes.md) |
| 2026-05-18 | [v0.14.2 split candidates](2026-05-18-v0.14.2-split-candidates.md) |
| 2026-05-26 | [v0.14.3 admin page rework](2026-05-26-v0.14.3-admin-page-rework.md) |
| 2026-06-11 | [v0.14.4 merge-candidates fix](2026-06-11-v0.14.4-merge-candidates-fix.md) |
| 2026-06-15 | [v0.14.5 sweep observability](2026-06-15-v0.14.5-sweep-observability.md) |
| 2026-06-16 | [v0.14.6 backup retention refinement](2026-06-16-v0.14.6-backup-refinement.md) |
| 2026-06-17 | [v0.14.7 little fixes](2026-06-17-v0.14.7-little-fixes.md) |
| 2026-06-17 | [v0.14.8 media-level sweep](2026-06-17-v0.14.8-media-level-sweep.md) |
| 2026-06-18 | [v0.14.9 cleanup sweep](2026-06-18-v0.14.9-cleanup-sweep.md) |
| 2026-06-22 | [v0.14.10 ratings QoL](2026-06-22-v0.14.10-ratings-qol.md) |
| 2026-06-22 | [v0.14.11 further QoL](2026-06-22-v0.14.11-further-qol.md) |
| 2026-06-23 | [v0.14.12 ratings page](2026-06-23-v0.14.12-ratings-page.md) |
| 2026-07-17 | [v0.14.13 reliability bug-fixes](2026-07-17-v0.14.13-bug-fixes.md) |
| 2026-07-18 | [v0.14.14 MAL API v2 migration](2026-07-18-v0.14.14-mal-api-migration.md) |
| 2026-07-19 | [anime score over the main story only](2026-07-19-anime-score-main-only.md) |
| 2026-07-23 | [v0.15.0 watchlist](2026-07-23-v0.15.0-watchlist.md) |
| 2026-07-26 | [v0.15.1 ratings ↔ watchlist coupling](2026-07-26-v0.15.1-ratings-watchlist-coupling.md) |
| 2026-07-26 | [v0.15.2 shareable cards](2026-07-26-v0.15.2-shareable-rating-cards.md) |
| 2026-07-27 | [v0.15.3 quality-of-life upgrades](2026-07-27-v0.15.3-quality-of-life.md) |
| 2026-08-06 | [performance baseline](2026-08-06-performance-baseline.md) |
| 2026-08-11 | [Claude Code setup restructure](2026-08-11-claude-setup-restructure.md) |
| 2026-08-12 | [Frontend docs restructure](2026-08-12-frontend-docs-restructure.md) |
| 2026-08-13 | [v0.15.4 efficiency improvements](2026-08-06-v0.15.4-efficiency-improvements.md) |
| 2026-09-18 | [v0.15.5 quality-of-life upgrades](2026-08-29-v0.15.5-quality-of-life.md) |
| 2026-10-04 | [v0.15.6 tests, CI, typing, rated coverage](2026-09-19-v0.15.6-test-and-ci-setup.md) |
| 2026-10-05 | [v0.15.7 original source](2026-10-05-v0.15.7-original-source.md) |
| 2026-10-09 | [v0.16.0 search engine rework](2026-10-07-v0.16.0-search-rework.md) |
| 2026-10-10 | [v0.16.1 search UI](2026-10-09-v0.16.1-search-ui.md) |
| 2026-10-11 | [v0.16.2 browse + news](2026-10-10-v0.16.2-browse.md) |
| 2026-10-21 | [v0.16.3 home + discover](2026-10-12-v0.16.3-home-and-discover.md) |
| 2026-10-28 | [v0.16.4 responsive pass, touch, genre groups](2026-10-23-v0.16.4-responsive-pass.md) |
| 2026-11-07 | [galaxy names](2026-11-07-galaxy-names.md) |
| 2026-11-11 | [v0.16.5 galaxy + e5 search](2026-10-30-v0.16.5-galaxy.md) |
| 2026-12-07 | [v0.16.6 recommender](2026-11-12-v0.16.6-recommender.md) |
| 2026-12-07 | [v0.16.6 recommender study](2026-11-12-v0.16.6-recommender-study.md) |
| 2026-12-12 | [v0.16.7 security & toolchain refresh](2026-12-10-v0.16.7-security.md) |
| 2026-12-21 | [v0.16.8 small fixes](2026-12-12-v0.16.8-small-fixes.md) |
