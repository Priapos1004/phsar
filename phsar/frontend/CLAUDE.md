# Frontend — design notes

SvelteKit + Svelte 5 runes + Tailwind 4 + shadcn-svelte. Loaded on top of root [CLAUDE.md](../../CLAUDE.md) when working in the frontend tree.

## routes/

One page per directory. SSR is on (adapter-node defaults, nothing opts out), but all
*data loading* is client-side: there are no `+page.server.ts` loads, the only
`+layout.ts` is the root navigation guard, which returns early off the browser, and the
auth pages' `+page.ts` only resolves their `?next=`. What a page *does* for a user is
specified in [USER_FLOWS.md](USER_FLOWS.md); why it is built the way it is sits in the
page itself.

| Route | Worth knowing before editing |
|---|---|
| `/anime`, `/media` | the two detail grains — conceptual siblings, so see the parallel-pages table in [rules/frontend.md](../../.claude/rules/frontend.md) before adding to one |
| `/ratings`, `/watchlist` | a `?tab=` switcher over a list tab and a Statistics tab. The page owns the fetches, so a tab switch never refetches. Whether a tab stays mounted or remounts differs between the two on purpose — each page states which and why |
| `/admin` | `?tab=` again, tabs eager-rendered and kept mounted. `AdminTabKey` in `lib/components/admin/types.ts` lists what adding one touches |
| `/settings` | `?tab=` once more, its tabs in the page's `TABS`. `RecommendationSettings.svelte` carries the history-start picker's reasoning |
| `/admin/jobs` | the sweep audit trail (`?uuid=`), rendered per `result_summary` version — the versions themselves are in [jobs](../../docs/features/jobs.md) |
| `/browse` | rows of anime; `BrowseCarousel.svelte` states why a row loads lazily. `/browse/[key]` and `/search/all` are the see-all pages, both over `SeeAllResults.svelte` |
| `/search` | `SearchBar.svelte`'s header states the one-source rule the page, the sheet and the chips follow; what survives an anime↔media switch is `carryAcrossView` in `lib/utils/search.ts` |
| `/library/add` | enqueues a scrape; the navbar bell owns everything after that |
| `/health` | liveness for the container platform |

Section filters reset from one `afterNavigate` in the root layout, via
`lib/utils/filterLifecycle.ts`.

## lib/components/

A component's reasoning lives in that component — usually a comment at the top of
its `<script>`, sometimes beside the markup it explains. This table names the files
that carry an area's reasoning; it is not an inventory of the tree.

| Area | Start here |
|---|---|
| Charts | `EChart.svelte` — the wrapper, and where the measurement and animation constraints are written down. Then `lib/echarts.ts`, `lib/utils/chartTheme.ts`, and `ratings/` for the charts themselves |
| Share card | `ShareDialog.svelte` (the capture), `ShareCard.svelte` (the layout budget, and which CSS the rasterizer reproduces), `lib/utils/shareContent.ts` (what a card may and may not say), `lib/utils/shareImage.ts` |
| Rating form | `RatingCard.svelte` (the watch-state guards), `ScoreDial`, `AttributeSelect` in `AttributeGrid` (the layout the form and the bulk dialog share), `RatingNeighbors`, `BulkRateDialog` |
| Attribute viz | `AttributeRadar` and `AttributeBadges` — the share card renders both unchanged, so each carries a prop existing only for that. `AttributeBadges` takes `media` on top. All three read `lib/utils/ratingAttributes.ts`, which owns the aggregation rules and the shared counting. `AttributeDetailBars` is page-only, coloured by `QUALITY_COLORS` in `lib/utils/chartColors.ts` |
| Watchlist | `WatchlistBookmarkIcon` with `BOOKMARK_MASK` in `lib/utils/watchlist.ts` (why a mask, and the copied lucide glyph), `listLines` in the same util (a bookmark tooltip's lines), drawn by `WatchlistTooltipBody`, with `WatchlistMarker` the bookmark on a cover or card, `WatchlistDialog`, `BulkWatchlistDialog`, and `watchlist/` for the page's own tabs |
| Admin | `admin/`, plus `BackupsCard`, and `MergeCandidatesCard`, `SplitCandidatesCard` and `DeleteCandidatesCard` over `lib/utils/curationQueue.svelte.ts` (their rows, when they reload, and what a refused action does). The job-detail page argues its own case in `src/routes/admin/jobs/+page.svelte`. `admin/RecommenderCard.svelte`, with `lib/utils/recommenderAudit.ts` holding the words the card and the job page share, and the card's drift chart |
| Session + status | `SessionTimeoutBanner` with `lib/utils/sessionTimeout.ts`, `MaintenanceBanner`, `JobBell`, `Toast`/`ToastHost`, `lib/stores/connection.ts` (the can't-reach banner the root layout shows: what sets it, and what clears it) |
| Browse | `BrowsePageRows.svelte` (a page's rows, Browse's and Home's), `BrowseCarousel.svelte` (one row: lazy load, the guest card, the return to a tile), `ScrollRow.svelte` (the paging arrows, shared by every sideways row), `PosterCard.svelte` (the tile, its coverage marking, its line and badge from the list's sort, and its reason dot, `RecommendationDot.svelte`, which the anime hero shares), `SeeAllResults.svelte` (a see-all's grid and its return to a tile), `lib/stores/browseRefinements.ts` (a see-all's toggles, the groups they form, and the widening rule), `DiscoverTab.svelte` (the wheel → mood flow and the mood's accent) with `DiscoverWheel.svelte` (the landing spin), `MoodReveal.svelte` (the cut from wheel to mood: its beats, and the swap under the flash) with `lib/utils/moodReveal.ts` (the canvas signatures and `BEAT`), `MoodParticles.svelte` and `lib/utils/discoverMoods.ts` (each mood's look, After Dark's `BAT` that the reveal and the banner both fly, the landing maths), `GalaxyTab.svelte` (the panel, its trail of picks, Find, the filters, the rankings it holds or fetches) over `GalaxyMap.svelte` (why it owns its ECharts instance rather than `EChart.svelte`, the camera, the covers) with `lib/utils/galaxy.ts` (the map's canvas-free arithmetic, its colours included), and `sortLine` / `unusualAnnouncedType` in `lib/utils/search.ts` |
| Search | `SearchBar.svelte` (the query box, and the one-source rule), `FilterSheet.svelte` (the staged filter sheet, which the galaxy map opens too), `GenreFilterField.svelte` (the genre groups, and why it warns rather than simplifies), `SortControl.svelte` (the sort menu the search and the see-alls share) with `SortOptions.svelte` (a sort menu's list, which the galaxy's Rank by pill shares), `DoubleRangeSlider.svelte` (the step grid, and why it writes only on commit), `ExpressionText.svelte` with `lib/utils/hugLines.ts` (how a chip's text breaks, and why a wrapped chip or tooltip needs measuring to fit its longest line), and `lib/utils/search.ts` for the filter tables, the genre checks, the sort options, the chips and the anime↔media carry |

Several of these render a verdict the backend owns — restorability, cycle membership,
merge, split and delete candidates, sibling order — and must not recompute it; the relevant
[feature doc](../../docs/features/) carries the contract. The trap in that group is
`admin/SweepTiersCard.svelte`, which argues at its bucket list why its tiers are not
the similarly-named ones in [jobs](../../docs/features/jobs.md).

## lib/

`api.ts` is the single API client. It owns the maintenance-503 behaviour and the
deliberate absence of a global 401 handler, both argued at the throw site, and the
read timeout, argued at `READ_TIMEOUT_MS`.
`types/api.ts` mirrors the backend's Pydantic schemas.

| Area | Start here |
|---|---|
| Stores | `stores/` — each file's header carries its own lifecycle. The one that catches people is `ratingScores.ts`: a real cache, so every rating write has to invalidate it. Caches derived from the ratings hang off that same call — its body is the list — caches over the watchlist off `refreshWatchlist`, and caches of catalogue data off `catalogueChanged` (`stores/jobs.ts`), rather than adding a second list of sites. `filterOptions.ts` is the opposite case — catalogue-global, and deliberately survives a logout |
| Filter persistence | `stores/persistedFilter.ts` — the factory, its version envelope, and the reset/snapshot/restore registry — under every section's filter store. `utils/filterLifecycle.ts` decides *when* a section resets; [navigation](../../docs/features/navigation.md) covers the rule |
| Per-user cleanup | `clearPerUserStores` in `routes/+layout.svelte`; anything keyed to *which* user belongs in it |
| Formatting | `utils/formatString.ts`, where the score rounding and step-awareness rules live, and the airing status's tone, "until" and finale estimate, which `AiringStatusBadge` draws on both heroes |
| Polling | `utils/poll.svelte.ts` — the one helper every repeating request goes through, and `POLL_MS`, where every cadence is chosen beside the others |
| Ratings + watchlist maths | `utils/ratingStats.ts`, `utils/watchlistStats.ts` — pure, unit-tested, and the reason there is no per-user stats endpoint. `buildWatchlistView` is the list tab's filter→verdict→rows pipeline; its header states why the order is load-bearing |
| Tier → style lookups | `utils/ratingCoverage.ts` (rated coverage), `utils/watchlist.ts` (readiness, watchtime), `utils/recommendation.ts` (how a recommendation and the hot levels render: the dot, the reasons' words, the hot badges, the levels' labels) — a row carries a raw state and a record in the util renders it, so the mapping is testable without a DOM |
| Charts | `utils/chartTheme.ts`, `utils/chartColors.ts`, `echarts.ts` |
| Share | `utils/shareContent.ts`, `utils/shareImage.ts` |
| Navigation | `utils/navigation.ts` — `buildDetailHref` and the closed `DetailOrigin` set; `utils/scrollFocus.ts` for the `?focus=` scroll anchor. How the carriers fit together is [navigation](../../docs/features/navigation.md) |
| Returning after a login | `utils/returnTo.ts` (the `?next=` param and its validation) and `utils/resumeSession.ts` (the `phsar.resume` filter stash). Mind the import graph — `resumeSession`'s header states the cycle it must not close, and the root layout carries the side-effect import that avoids it. Why the two are split: [navigation](../../docs/features/navigation.md) |
| Theme | `themes.ts` with `app.css` |

## The rest of the tree

- `lib/components/ui/` — shadcn-svelte primitives. Mostly untouched, but not
  off-limits: `ui/tooltip/tooltip-content.svelte` carries the app's themed surface, and
  other primitives carry local edits too (e.g. the dialog's `grid-cols-1` column, theming,
  row styling, a slider key the comment there explains, the select item's click-through
  guard). Diff against upstream before re-syncing one from shadcn.
- `app.css` — the theme system: `@property` registration, `@theme inline` `var()`
  indirection, the `.theme-*` override classes and the gradients. The file itself
  explains why the `:root` defaults cannot be left to `@property` alone.
- `art/` (beside `src/`) — the theme pics' PNG originals, neither served nor in the image;
  `themes.ts` carries the commands that convert them into `static/profile_pics/`.
- `tests/` — Vitest with `@testing-library/svelte`. `setup.ts` mocks the SvelteKit
  modules and carries the one non-obvious hook, a flush for bits-ui's deferred
  body-scroll-lock restore.
