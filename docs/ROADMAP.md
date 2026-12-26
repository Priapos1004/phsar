# Phsar Roadmap — Feature Design & Planning

This document captures design decisions from the feature brainstorming session.
Once all features are discussed, this becomes the basis for GitHub issues and milestones.

---

## Feature 1: Ratings System

### DB Design

**Rating table** (per user, per media — extends existing model):

| Field | Type | Required | Notes |
|---|---|---|---|
| `rating` | Float 0-10 | yes | Two decimal precision in DB, UI step controlled by user settings |
| `watch_status` | Enum | yes | completed / on_hold / dropped; every status reached and every rewatch log to `watch_events`, `watched_count` counts the completions |
| `episodes_watched` | Integer | no | Auto-filled on "completed" if total known; nullable for unknown ep counts; backfilled by data update pipeline |
| `note` | String | no | Anime-wide notes go on one media (first/last selected) |
| `pace` | Enum | no | slow / normal / fast |
| `animation_quality` | Enum | no | low / normal / good / very_good |
| `has_3d_animation` | Enum | no | none / partial / full |
| `watched_format` | Enum | no | sub / dub / both |
| `fan_service` | Enum | no | none / rare / medium / heavy |
| `dialogue_quality` | Enum | no | flat / normal / deep |
| `character_depth` | Enum | no | flat / normal / complex |
| `ending` | Enum | no | open_cliffhanger / not_satisfying / satisfying / great |
| `story_quality` | Enum | no | weak / average / good / outstanding |
| `originality` | Enum | no | conventional / unique / experimental |

**RatingSearch table** (new, mirrors MediaSearch pattern):
- `rating_id` (FK)
- `note_embedding` (Vector 384-dim) — generated when note is saved/updated

### Key Decisions
- Ratings always live at media level — no anime-level rating table
- "Rate whole anime" = UI/service convenience: select multiple media, write one Rating row per media with same score
- Note attached to first/last selected media when bulk-rating
- Watch status is an explicit `watch_status` enum (completed / on_hold / dropped — replaced the `dropped` boolean in v0.14.10), not derived from episodes_watched vs total, because media.episodes can be NULL, can change, and intent matters
- `episodes_watched` nullable — data update pipeline backfills when episode counts become available
- All attributes are scales (not positive-only flags) for richer filtering and analysis
- Attributes are personal per-user opinions, but designed so cross-user aggregation works later
- Users only see their own ratings
- Rating something on watchlist → pop-up asks if it should be removed
- Ratings and watchlist are independent (all four combinations valid)

### Future Features
- "Give it a second chance" browsing section (dropped anime) — computed from ratings data
- "I break up before it breaks me" section (dropped bad anime) — computed from ratings data
- "Love it or hate it" recommendations — derived from MAL vote distributions + user ratings

### Achievements System (v0.18.0+)

**Achievement table** (definitions):

| Field | Type | Notes |
|---|---|---|
| `id` | PK | |
| `name` | String | internal identifier |
| `title` | String | funny display title for user profile (e.g. "Truck-kun Tamer", "Isekai Veteran") |
| `description` | String | how to unlock |
| `rarity` | Enum | e.g. common / uncommon / rare / epic / legendary |

**UserAchievement table** (junction):

| Field | Type | Notes |
|---|---|---|
| `user_id` | FK → users.id | |
| `achievement_id` | FK → achievement.id | |
| `unlocked_at` | DateTime | when achieved |

**Behavior:**
- After each rating, a service checks if new achievements are triggered
- Milestones: 1, 5, 10, 50, 100, 150, 200... anime watched / time watched / all MAL genres covered
- Genre titles: funny titles based on most-watched genre
- User profile shows rarest 1-3 titles from their unlocked achievements
- Achievement overview page on user profile (all achievements, locked and unlocked)
- Private — not visible to other users

---

## Feature 2: Anime-Level Aggregation & Pages

### Anime-Level Search (new default)

**New endpoint:** `GET /search/anime` — groups media by parent anime, returns aggregated results.

**Aggregation rules:**

| Field | Aggregation |
|---|---|
| Score | Average MAL score across all media |
| Total watch time | Sum across all media |
| Episodes | Sum across all media |
| Vector search (description) | Average cosine distance across all media of an anime — consistently relevant anime ranks higher than single lucky match |
| Title search | Fuzzy substring match over the anime's own titles and every one of its media's |

**Filter behavior at anime level:**

| Filter | Logic |
|---|---|
| Genre | Strict majority (>50% of media must have genre). 1/1=yes, 1/2=no, 2/3=yes, 2/4=no |
| Studio | Any (if any media has the studio, anime matches) |
| Season | Any (match if any media aired in that season) |
| Airing status | Can have multiple statuses simultaneously. "Currently Airing" if any media is currently airing. "Not yet aired" if any media is not yet aired. "Finished Airing" only if all media are finished. An anime can be both "Currently Airing" AND "Not yet aired" (e.g., season 3 airing now + season 4 announced). Filtering: anime matches if it has ANY of the selected statuses. |
| Media type, relation type | Any |
| Age rating | Max across all media (e.g., if one OVA is R+ but rest is PG-13, anime shows R+ so PG-13 filter excludes it) |
| Range filters (score, episodes, watch time, etc.) | Applied against aggregated values (avg score, sum episodes, sum watch time) |

**Search toggle UX:**
- Default view: anime-level search
- Separate toggle (not in filter panel — it's a view change, not a filter)
- Toggle switches between anime and media result views

### Anime Detail Page (`/anime?uuid=...`)

- Anime metadata: title, names, cover image (from anime table), description, age rating, genres, studios, seasons, airing status, total episodes, total watch time, avg score
- List of all media (clickable → media detail page)
- User's ratings summary for this anime (if any exist)
- "Rate all" action: select multiple media, apply same score in bulk
- Watchlist actions: add all media to watchlist / remove all from watchlist / select specific media to add

### Media Detail Page (`/media?uuid=...`)

- Full media info (expanded version of MediaInfo card)
- Rating UI: popup/modal for creating/editing a rating
- Link back to parent anime page
- User's existing rating displayed (if exists)
- Watchlist action: add/remove this media from watchlist

### Key Decisions
- Vector search results don't surface which media matched — feels like browsing anime, not media
- Anime cover shown on anime page is from the anime table (not media covers)
- Media-level search stays available via toggle for power users

---

## Feature 3: User Settings & Profile

### DB Design

**UserSettings table** (one-to-one with User, separate from User to keep static/dynamic apart):

| Field | Type | Default | Notes |
|---|---|---|---|
| `user_id` | FK → users.id | required | unique, one-to-one |
| `theme` | Enum | default | Theme key: default / red / blue / green — controls app colors + hero pic |
| `name_language` | Enum | english | english / japanese / romaji |
| `default_search_view` | Enum | anime | anime / media |
| `rating_step` | Enum | 0.5 | 0.5 / 0.25 / 0.1 / 0.01 |
| `spoiler_protection` | Boolean | false | Hides descriptions and covers of unrated media. Default set during get-started onboarding. |

### Theme System
- Themes: default (purple), red (crimson), blue (ocean), green (forest) — each with a
  character pic shown as the home page hero banner (InfoDiashow)
- The user's choice must survive the first paint, so it is applied before hydration
  rather than by a component
- How it is wired — the custom-property indirection and `.theme-*` classes, the central
  config, the per-theme chart palettes that dodge hue clashes, the pre-hydration script —
  is in `app.css`, `lib/themes.ts`, `lib/utils/chartColors.ts` and `app.html`, each with
  its own reasoning; `app.css` records why the `:root` defaults cannot be left to
  `@property` alone

### Spoiler Protection Behavior

**Scope:** Media-level only. Anime search cards and anime-level descriptions are always safe (cover is poster art, description is from first main media).

**Three levels:**
- `off` — No protection, everything visible
- `blur` — Blur covers + descriptions of media beyond the spoiler frontier. Per-item click-to-reveal.
- `hide` — In media search: backend filters out media beyond the frontier (correct pagination via `WHERE media.id IN (...)`). On detail pages: falls back to blur behavior (user explicitly navigated there).

**Spoiler Frontier Algorithm** (per anime, media sorted chronologically by `season_year → season_name → mal_id`):
1. Extract **anchor** media in chronological order. Anchors are `relation_type == 'main'` OR `relation_type == 'alternative_version'` (refined in v0.14.1: retellings extend the story, so each alt-version gates the next — rating Eva TV reveals Rebuild Movie 1 but not Movies 2-4)
2. If no ratings exist: first anchor media is visible (or first media if no anchor exists), everything else is protected
3. If ratings exist: find the last rated anchor → the next unrated anchor after it is the **frontier**
4. All media chronologically up to and including the frontier are visible (including side stories, summaries, ONAs between rated anchors and frontier)
5. All media after the frontier are protected

**Example:**
```
S1 (main, rated)      → visible
S2 (main, rated)      → visible
ONA (side_story)      → visible (before frontier)
Summary               → visible (before frontier)
S3 (main, NOT rated)  → visible ← frontier (next main to watch)
OVA (side_story)      → BLUR/HIDE (after frontier)
S4 (main)             → BLUR/HIDE
S5 (main)             → BLUR/HIDE
```

**Implementation:** `GET /ratings/spoiler-visibility` endpoint computes visible media UUIDs. Frontend stores as `Set`. Detail pages compute frontier locally for fresher data. Reusable `SpoilerGuard.svelte` component wraps covers/descriptions.

### Key Decisions
- No profile visibility setting — users are always separated
- Cross-user data only used in background for recommendations and aggregate browsing ("others rated 8.5+")
- No NSFW filter for now (can be added later as a setting)
- No notification setting yet (deferred until content pipeline feature)
- Theme selection controls both app colors and hero character pic (unified setting, not separate)
- Settings created with defaults when user account is created

### Implementation Note (from v0.10.0)
- When `rating_step` changes, existing ratings may have precision that doesn't match the new step (e.g. a score of 7.25 saved with step 0.25, then user switches to step 0.5). Decide on display behavior: show the stored value as-is (preserving precision), or round to the current step for display consistency. The score input already uses `clampAndSnapScore(val, step)` which will snap on edit, but read-only display needs a policy.

---

## Feature 4: Content Pipeline (Add Anime, Updates, Seasonal Scraping)

### User-Triggered "Add Anime"

**Who**: Any user except `restricted_user`.

**Flow:**
1. User enters a title or a MAL id
2. Server creates a job entry in DB, starts background processing
3. Scraper BFS traverses MAL relations, fetching media details and generating embeddings
4. User sees status in navbar bell/notification area

**Rate limiting:**
- Max 4 concurrent scrape jobs per user
- Job table tracks status: `queued → running → completed → failed`
- Race guard: `SELECT ... FOR UPDATE` on user's running jobs before allowing new one
- If user has 4 running jobs, new request is rejected until one completes

**Progress tracking (stage-based, honest about growing totals):**
- "Discovering related media... (found 12 so far)"
- "Fetching details: 3/12 discovered..."
- "Fetching details: 12/23 discovered..." (denominator grows as BFS finds more)
- "Generating embeddings: 5/23"
- "Done — added [Anime X] with 23 media entries"

**Job table:**

| Field | Type | Notes |
|---|---|---|
| `id` | PK | |
| `user_id` | FK → users.id | who triggered it |
| `status` | Enum | queued / running / completed / failed |
| `stage` | String | current stage description |
| `media_discovered` | Integer | total found so far (grows during BFS) |
| `media_processed` | Integer | fetched/embedded so far |
| `anime_title` | String | for display |
| `result_summary` | String | nullable, filled on completion |
| `error_message` | String | nullable, filled on failure |
| `created_at` | DateTime | |
| `completed_at` | DateTime | nullable |

### Deduplication ✓ shipped (commit 6 of v0.14.0, closes #29)

**Three detectors feed the `merge_candidates` table:**
1. **`title_studio`** — `max(SequenceMatcher.ratio, longest_match_size / min(len)) ≥ 0.85`, gated by studio overlap. The containment branch catches `"X" ⊂ "X: Subtitle"` cases that pure ratio under-counts.
2. **`title_desc`** — title score ≥ 0.5 AND description-embedding cosine ≥ `DESC_THRESHOLD`, also gated by studio overlap. Catches Dr. Stone / Dr. Stone: New World where the subtitle pushes title alone below the rule-1 threshold but the synopses lock onto the same characters/world.
3. **`relation_link`** — `media_relation_edges` sidecar links a media to media owned by a different anime via a strong-link MAL relation (`sequel`, `prequel`, `alternative_version` — the same `ALT_CHAIN_EDGES` set the relation classifier uses to build a chain). Strongest signal (MAL itself asserting the connection); no title or studio gate. The sidecar is the **single source of truth** — save, update_sweep, and backfill all converge through `find_cross_anime_relation_pairs` / `MergeCandidateDAO.get_cross_anime_relation_pairs` so the signal fires identically regardless of which job created the anime rows or when (the Evangelion-shape: NGE TV and Rebuild Movies as separate scrapes were missed by the original BFS-derived path).

**MAL-ID match remains:** `MalIdAlreadyExistsError` raised at save-time if a media's mal_id already exists; this is the hard pre-detector guarantee.

**Admin review only — no auto-merge, no Discord webhook.** Pending candidates surface in the admin panel's Merge Candidates card. Admin merges (re-parents B's media onto A, deletes B with cascade) or dismisses (status flip, row stays so re-detection skips it). Both decisions survive across restarts via the unique `(anime_a_id, anime_b_id)` constraint + `seen_pairs` pre-fetch in detection.

**BFS boundary rule (shipped):**
- Crossover relations no longer get traversed: `JikanScraper.search_title` records the crossover anime in the relation graph but skips its `fetch_relations` call. Naturally separates franchises like FATE into distinct anime entries.
- BFS persists every captured edge (filtered only for crossover / character / adaptation / alternative_setting at parse time) into the per-media `media_relation_edges` sidecar. The merge detector reads from that sidecar (see detector #3 above) — the BFS no longer needs to surface a per-graph cross-link signal of its own.

**Backfiller:** `merge_detection_service.backfill_merge_candidates` runs in app lifespan after `backfill_embeddings`. One-shot existing × existing pair sweep so duplicates that pre-date the detector get flagged on first restart after upgrade. Idempotent: pre-fetched seen-pairs short-circuits subsequent restarts.

**v0.14.1 extensions:**
- Detection now also runs at the end of `save_search_results` covering new × new (single-scrape duplicates surface without waiting for a restart). Save-time + startup-backfill together cover all three pair classes (new × new, new × existing, existing × existing).
- Admin can re-trigger the existing × existing backfill on demand via `POST /admin/merge-candidates/backfill` — primarily for the post-restore workflow (restore is synchronous, so the lifespan-startup backfill never sees the restored catalog).
- Each pending pair carries a **reclassification preview**: per-media diffs (`old_relation_type → new_relation_type`) that would land if A absorbed B, surfaced inline in the admin card so structural impact (substance-gate demotions, alt-version labels, anchor flips) is visible before clicking merge.
- Merge survivor flow runs `anime_relation_service.reclassify_anime` over the consolidated set — rewrites the 7 umbrella fields only on cross-field drift, regenerates the anime embedding only when title-affecting fields shifted.

### Maintenance Window ✓ shipped (commit 7a of v0.14.0)

Foundation for any destructive/long-running periodic job. Consumed by both the data-refresh sweep (7b) and the seasonal sweep (commit 8).

- **Sidecar tables** (`anime_freshness`, `media_freshness`) hold operational state outside the canonical catalog rows so sweep cadence can't leak into Pydantic schemas via `model_dump()`. Each row is born with a sidecar; the migration backfilled existing rows to the parent's `created_at`.
- **`core/maintenance.py`** module-level `_active` (already from v0.13.0 backup restore) gains `_scheduled_at`. The cron schedule endpoint sets `_scheduled_at` to a future timestamp; the worker brackets each sweep dispatch with `set_maintenance(True/False)` + `set_scheduled_at(None)` in try/finally so a crash can't leave the flag stuck.
- **`MaintenanceGateMiddleware`** (pure ASGI class) returns 503 `{maintenance: true}` for everything except `/`, `/health`, `/maintenance/status`, `/admin/jobs/schedule-sweep`, `/admin/jobs/schedule-seasonal`, `/admin/jobs/schedule-nightly`. Registered BEFORE `CORSMiddleware` so CORS ends up outermost — `app.add_middleware()` prepends, so registration order reverses the apparent stacking. Without that ordering, cross-origin 503s drop CORS headers and the browser blocks them.
- **`MaintenanceBanner`** sticky at the top alongside the navbar (single sticky container in `+layout.svelte`); renders a `Notice` card with a countdown when within 30 min, "in progress" while active. Subscribes to the auth token store + a `maintenanceRefresh` bump signal so it reacts in ms to login transitions and 503-with-maintenance responses, not just the 60s poll.

### Automated Updates (Periodic)

**Triggered via**: Coolify scheduled task (cron) calling `POST /admin/jobs/schedule-nightly?delay_minutes=20` — the combined daily entry that enqueues backup + `update_sweep` + (on Sundays UTC) `seasonal_sweep`. The three single-purpose endpoints (`schedule-sweep`, `schedule-seasonal`, `backups/auto`) remain for ad-hoc triggers. All four endpoints share `JOBS_CRON_TOKEN` and are allowlisted in the maintenance gate.

**Status:** ✓ shipped end-to-end. Data-refresh dispatcher + tier query landed in commit 7b; relations probe + coalesced spoiler recompute landed in commit 7c (closes #30).

**What 7b shipped (data refresh):**
- `update_sweep` dispatcher tier-selects due anime via a 4-tier OR query (LEFT JOIN against `anime_freshness`):
  - Tier 1: any media currently airing → always due
  - Tier 2: `stable_check_count < 3` → still stabilizing
  - Tier 3: last-checked > 7 days AND has a main media whose `aired_from` is within `SWEEP_RECENT_MAIN_YEARS` (refined from "any main media exists" so dormant main-only franchises don't ride weekly cycles)
  - Tier 4: last-checked > 180 days → long-tail safety net
- For each due anime: refreshes child media via `/anime/{id}/full`, diffs `score`/`scored_by`/`episodes`/`airing_status`/`aired_to`. **Per-anime commit + per-anime try/except** — a worker crash mid-sweep preserves earlier successes; a single bad MAL response fails *that* anime only.
- Score and scored_by are bundled through `_weighted_score(score, scored_by) = score * log10(scored_by + 1)` and only count as stability-resetting when `abs(new − old) >= 0.05`. Without this, every popular anime (One Piece, BNHA, Naruto:Shippuuden) would never stabilize because daily vote drift moved `scored_by`. New values are written through to the DB regardless; the threshold gates only the stability *signal*.
- Episodes-was-NULL → known: `logger.info(...)` only. Per-user `episodes_watched` is NOT auto-set because we don't know what the user actually watched.

**What 7c shipped (relations probe + coalesced spoiler recompute):**
- Probe runs on **tier 3 + tier 4** (`not currently_airing AND stable_check_count >= 3`). Tier 4 was added on user feedback — long-tail franchises can announce sequels years post-finale, and the 6-month cadence is the right place to catch them. Tier 1 stays excluded (re-checked nightly anyway); tier 2 stays excluded (brand-new shows have no announcement to discover yet).
- **Per-Main-seed BFS** via `JikanScraper.search_title(seed_mal_id=...)`: one BFS per Main media on the parent anime, fresh `visited_ids` each pass. The mal_id-based seed bypasses the fuzzy `q=<title>` top-3 lookup user_scrape uses — early prototype hit that path and pulled Bocchi the Rock! into a Vigilante S2 lookup because MAL's fuzzy search ranked an unrelated "2nd Season" token highly. Per-main isolation lets the probe reach disjoint sub-graphs (e.g., the Vigilante branch off BNHA, where Vigilante S1 is a side-story under BNHA and `search_title`'s BFS would otherwise stop expanding once BNHA's main is found).
- New `save_service.attach_search_result_to_anime` saves discovered media under the existing parent anime — no new Anime row, no fuzzy main-story-required check that would drop orphan side-stories like a freshly-announced TVSpecial.
- **Two commits per anime**: step 1 (field-diff + MediaFreshness) always durable; step 2 (probe + AnimeFreshness) only commits on probe success. A probe failure leaves AnimeFreshness untouched so the next sweep re-selects the anime via tier 3/4 — the field-diff work isn't lost.
- The dispatcher calls `refresh_spoiler_cache_for_all_users` once at the end if any new media landed — coalesced because the probe path saves through `save_service.attach_search_result_to_anime` (which never recomputes) instead of `save_search_results` (which always does), so a 200-anime sweep with 50 new media triggers exactly one cache recompute instead of 50.
- **Bonus fix surfaced by end-to-end testing:** `JikanScraper.search_title` was inserting `media_type=None` anime into `media_unwanted` as "Unknown" even when `airing_status="Not yet aired"` — just-announced sequels got permanently blacklisted before MAL had classified them, and never got picked up once they aired. Now skipped silently; `media_unwanted` only catches true MAL anomalies. Alembic migration `2f1a8e3c4d5b` clears the existing Unknown backlog so previously-trapped anime can be rediscovered by the next sweep.

**Frequency**: Coolify cron daily. Tier query LIMITs at `JOBS_SWEEP_MAX_PER_RUN` (default 500) so a fully-saturated catalog still completes within a maintenance window.

**What 7d shipped (post-review hardening):** Seven commits stacked on the v0.14.0-update-sweep branch addressing reviewer findings before PR merge.

- **Score-write guard (`2b80641`):** `_apply_media_diff` was treating `payload["scored_by"] or 0` as authoritative and unconditionally writing it back. MAL's scored_by is None or > 0 (never literally 0), and `extract_information` coerces None → 0 to satisfy the not-null insert column — so a 0 during a refresh meant the field was omitted, and we'd silently overwrite a populated 5M-vote count with 0 (also tripping the structural-reset branch and dragging the row back to tier-1 cadence). Skip the score write when `scored_by` is falsy. Mirrors the existing `airing_status` guard.
- **Unwanted-media flush propagation (`2b80641`):** the probe's `create_unwanted_media` call was wrapped in a bare `except` that swallowed flush() failures. An IntegrityError or connection drop would leave the session in `PendingRollbackError` and the next `attach_search_result_to_anime` would surface as a confusing cascade. Drop the inner try/except — let the failure propagate to the outer probe handler which already does the right thing.
- **Drop dead `defer_spoiler_recompute` parameter (`60c6e7a`):** never invoked with `True`; CLAUDE.md described a fictional mechanism. Removed.
- **Schedule-sweep clobber + delay bound (`91fa580`):** the worker's `finally` unconditionally cleared `_scheduled_at`, so a Coolify cron retry that landed mid-sweep (allowlisted endpoint) would write the next window's timestamp and have it wiped on exit. Now we only clear if the timestamp is in the past — future ones belong to a different window. Plus `delay_minutes` switched to `Query(20, ge=0, le=1440)` for defense-in-depth.
- **Jikan rate limiter (`e9ce488`):** class-level `asyncio.Lock` + monotonic-time gate spaces request *starts* at ~2.85 req/s (under MAL's 3 req/s). Without it, a 200-anime sweep would burst hundreds of requests as fast as TCP allows; tenacity caught the 429s but didn't avoid them.
- **Sweep-selection indexes (`e9ce488`):** new migration `8d4f2a1c9e7b` adds `ix_anime_freshness_last_checked_at` (the ORDER BY), `ix_media_airing_now` (partial on `media(anime_id) WHERE airing_status = 'Currently Airing'`), and `ix_media_main_aired_from` (composite for the recent-main EXISTS as index-only). Resolves the open follow-up flagged in the v0.14.0 compound doc.
- **Spoiler recompute hoist (`2eba9b4`):** `refresh_spoiler_cache_for_all_users` was O(users × media) — the catalog read ran inside the per-user loop. Hoist the snapshot once and pass it through to a new `_recompute_user_against_catalog` worker; `recompute_visibility_for_user` (seeders) builds a single-user snapshot and delegates to the same worker, so the delete + bulk-insert tail isn't duplicated.
- **`MaintenanceGateMiddleware` extracted (`951873d`):** moved out of `main.py` into its own `core/maintenance_middleware.py` module. The middleware's invariant comments (pure-ASGI choice + CORS-must-wrap-it ordering) travel with the class.
- **Sweep loop refactor + test harness (`096be4e`):** extract `_try_step1_refresh` / `_try_step2_probe` so the loop reads as straight orchestration instead of two near-identical try/except blocks. Add a `_run_dispatcher_harness` test helper bundling the four monkeypatches the dispatcher integration tests duplicated 8+ times.

### Seasonal Scraping

**Triggered via**: Coolify scheduled task (weekly).

**What it does:**
- Scrapes all anime from the current MAL season
- Adds new anime not already in DB
- Deduplication rules apply (MAL ID check, title similarity flagging)
- Starts from the season the feature launches, going forward only

### Retire "umbrella" from the code

Out of the UI already ([UI copy](../.claude/rules/frontend.md#ui-copy)), not yet out of the
code. A branch of its own, because the word is stored: `update_sweep`'s `result_summary`
keys `anime_umbrella_changes` and `counters.umbrella_reclassed` change shape
([versioning](features/jobs.md#result_summary-versioning)). Settle the replacement first —
bare "anime" already means the row, so "the umbrella fields" need a name of their own.

---

## Feature 5: Watchlist ✓ shipped (v0.15.0)

### DB Design (as shipped)

The original design (a `WatchlistTag` many-to-many junction, tags and entries as independent dimensions) was **reworked to one tag per entry** during implementation — a simpler mental model ("which list is this on?") and a cheaper query surface than multi-tag membership. Migration `b7f3a1c9d2e5` dropped the `watchlist_tag` join table.

**Watchlist table** (per user, per media — one entry per `(user, media)`):

| Field | Type | Notes |
|---|---|---|
| `user_id` | FK → users.id | ON DELETE CASCADE |
| `media_id` | FK → media.id | ON DELETE CASCADE |
| `tag_id` | FK → tag.id | **required**, ON DELETE CASCADE — exactly one tag (list) per entry |
| `note` | String(1000) | optional |
| `priority` | Integer 1-3 | NOT NULL, server_default 3 (1=high … 3=low; the UI defaults to 3) |

**Tag table** ("list" is the UI term; per user):

| Field | Type | Notes |
|---|---|---|
| `user_id` | FK → users.id | |
| `name` | String(50) | free-text, unique per user (`unique_user_tag`) |
| `color` | String(7) | hex color |
| `is_default` | Boolean | the immutable per-user default "Watchlist" list; at most one per user (partial unique index `uq_tag_one_default_per_user`) |

### Key Design (as shipped)
- **One tag per entry** (a required `tag_id` FK, not a junction) — one list per media, one entry per (user, media). Priority is an independent 1–3 dimension.
- **Immutable default "Watchlist" list**: every non-restricted user gets one (seeded on registration + a startup backfill); it can't be renamed/recolored/deleted, so there's always a stable preselect and a reassign target when another list is deleted. Its reserved color is kept out of the user palette. Deleting a list offers reassign-to-default vs cascade; the default's only bulk action is "empty".
- Storage at media level; the overview page toggles between **anime grain** (default — aggregates a franchise's watchlisted media, most-urgent priority + gradient bookmark when it spans lists) and **media grain** (one card per entry).
- **Colored bookmarks everywhere** a media/anime appears (search cards, hero, media table, related-media carousel), tinted to the list's color — a hard-stop gradient when an anime spans several lists.
- **No spoiler-frontier interaction** — a watchlist entry is "want to watch", not "watched", so watchlist writes deliberately never recompute spoiler visibility (unlike ratings). The "rating a watchlisted anime → popup asks to remove it" coupling (Feature 1 key decision) is **deferred to v0.15.1** — v0.15.0 keeps ratings and watchlist fully independent.
- Restricted (guest) users can't watchlist (router 403s; excluded from the default-tag seeders).

### Watchlist Page UI (as shipped)
- `/watchlist` with a `?tab=` switcher: **Watchlists** (entries — grid priority-band grid or sortable table, anime/media grain toggle, multi-select list-union filter) + **Lists** (create/edit/delete/empty lists).
- Deferred to later versions: the "In watchlist" search filter (`watchlisted` API v0.16.0, toggle v0.16.1) and the browse page's watchlist refinement (v0.16.2).

---

## Feature 5b: Browse Page

### Concept
Separate page/route — the "deep dive" version of home page sections.

**Refinements**: per-carousel filter sets — docs/features/browse.md

### Sections (horizontal scrollable card rows — Crunchyroll-style, same as home page)
- **Recommendation algo** — ✓ built as Home's row instead (v0.16.6, [recommender](features/recommender.md)): one ranking per user, with no algorithm to choose
- **Give it a second chance** — dropped anime (from ratings data)
- **Continue watching** — anime on watchlist with partial ratings (e.g. watched S1, S2 waiting)
- **Genre-based sections** — ✓ built as Discover's moods (v0.16.3, [browse](features/browse.md#discover-draws-one-mood-a-day))
- **Unexplored territory** — cluster-based discovery, anime outside user's usual selection
- **Others also liked** — cross-user signal (users who rated similar anime highly)
- **Rising on MAL** — high `log(scored_by) * score` weighting

### Recommendation Algorithms (iterative, start simple)

**v1 (simple):**
- Weighted MAL score: `log(scored_by) * score`
- Top watchlist picks: prio 3, mix of old and new additions
- "Others also liked" based on overlapping high ratings

**v2+ (advanced, future):**
- User rating + actuality combo
- Pattern prediction (isekai → romance cooldown cycle detection)
- HDBSCAN clustering over description embeddings — find gaps in user's coverage
- Production company analysis over embeddings

### Parked tabs (right of Discover)
- **Galaxy** — ✓ built (v0.16.5, [galaxy](features/galaxy.md)): a 2D map of the catalogue over combined embeddings (description, genres …), zoom, hop between neighbours, light what the search's filters keep. Next:
  - **"Show on the map" from a see-all page** — later: some rows search descriptions (Discover's moods), and a description match is a ranked list cut at a margin, which lit stars cannot show; the link waits for a way to draw that on the map.
  - "Six degrees" from one anime to another.
  - **A rebuild's detail page** (how the groups changed) — once a real refit over hand names shows what to look at. The old groups go with the old fit, so the page records its data from the refit it reports on.
- **Games** — tonight's tournament (a bracket ending in one pick), higher or lower on MAL score, a swipe deck onto the watchlist; new row formats (ranked top-10, spotlight, blind box, versus) may live here too

### Key Decisions
- One recommendation ranking per user rather than an algorithm selector ([recommender](features/recommender.md#the-ranking))
- Advanced recommendation algos are separate work items — not blocking browse page v1
- Browse page and home page share section components but home is lightweight subset

---

## Feature 5c: Home Page

### Concept
Eye-catching landing page — light version of browse, serves new and returning users.

### Sections (horizontal scrollable card rows — Crunchyroll-style)
- **Current season diashow** (existing) — rotate through new anime of the season
- **Shit You Might Dig** — ✓ built (v0.16.6, USER_FLOWS §3, [recommender](features/recommender.md)): what your ranking recommends, first on Home
- **Lucky find**, **New to the catalogue** — built in v0.16.3 (USER_FLOWS §3). The planned Upcoming row is dropped: the News tab covers it

### UI Pattern
- Horizontal scrollable card rows (like Crunchyroll app) for all sections
- Same pattern used on browse page — lots of options in compact space
- Anime cover cards that scroll left/right

### Key Decisions
- One ranking per user, served as Home's row, the For you sort and the Recommended only filter
- Home page sections reuse browse page components (lighter presentation)
- For logged-out / new users: show season diashow, popular, recently added (skip personalized sections)
- `RelatedMediaCarousel` (from v0.10.0) is a starting point — generalize it into a reusable horizontal card carousel component that accepts any card content (anime covers, media cards, recommendations) for both browse and home page sections

---

## Feature 6: Search & Browse Enhancements

### Approach: One Search Bar, Contextual Filters
- Reuse the same SearchBar component everywhere, with context-dependent filter options
- On `/search`: full filters + two new toggles: "in watchlist" / "already watched"
- On watchlist page: same search bar, pre-filtered to watchlist items, plus tag/priority filters
- On browse page: same search bar, collapsed by default (sections are main navigation)
- Avoids building multiple search components

### New Filters
- **In watchlist** (boolean toggle) — filter results to only anime on user's watchlist
- **Already watched** (boolean toggle) — filter to anime the user has rated
- These require joining against user's watchlist/ratings tables in the search query

### General Browsing
- Browse page (Feature 5b) covers this — sections + search bar with filters gives full browsing capability
- No separate "all anime" page: an empty search lists the whole catalogue, and each carousel has its see-all page

### To study
- **Franchise mentions in description searches.** Through [the anime grain's literal test](features/search.md#description-search) a long franchise surfaces on the strength of one movie or side story, in several of Discover's description rows at once. Counting only main-story mentions would cut them; measure what it removes, and which sequel-only hits it would cost, before deciding.
- **Discover's no-repeat rule on today's catalogue.** Counted as [browse](features/browse.md#discover-draws-one-mood-a-day) counts it, several moods' rows now share far more than the bar allows (isekai and reborn share most of their pools). Re-tune those rows, or restate how the bar is counted for random rows; `discover_rows.py` in the remeasure-embeddings skill lists the pairs.

---

## Feature 7: User Data Export

### What
- User downloads their own data as flat media-level rows (one row per media with a rating or watchlist entry)
- No embeddings included
- Purpose: personal analysis of own ratings and watchlist data

### Format
- CSV or JSON (user chooses via query param)
- Endpoint: `GET /users/export?format=json|csv` (authenticated, user/admin only)
- Filename: `phsar_export_{username}_{YYYY_MM_DD}.json/csv`

### Contents per row
- **Anime/media catalog**: anime_title, (anime_name), title, (name), anime_mal_id, mal_id, type, relation, episodes, episode_duration_seconds, season, season_year, age_rating, mal_score, mal_scored_by
- **Rating data** (null if only watchlisted): rating, watch_status, watched_count, episodes_watched, rating_note, rated_at, rating_updated_at, + 11 attribute enums
- **Watchlist data** (null if only rated): watchlist_priority, watchlist_note, watchlist_tag, watchlist_added_at
- **Conditional name columns**: `anime_name` and `name` only included when user's `name_language` setting is not romaji and at least one resolved name differs from the romaji title

### Key Decisions
- Flat media-level structure (not separate ratings/watchlist sections) for analysis-ready data
- Includes MAL scores for correlation analysis, season/age_rating/duration for user analytics
- Name columns are conditional to avoid empty columns when user uses romaji

### Future
- Document the export schema (column definitions, conditional columns, format differences) on the getting-started page

---

## Feature 8: Database Backup & Restore

### Why
- Users will invest significant effort (200+ ratings) — data loss is unacceptable
- Need both automated snapshots and manual restore capability

### Approach: pg_dump + dual storage

**Server-side (automated):**
- Admin endpoint triggers `pg_dump` → compressed backup file
- Stored on server disk (or object storage if available)
- Coolify cron for scheduled backups (daily or weekly)
- Admin can download backup file or trigger restore via admin panel

**Local backup (safety net):**
- Admin can download dump file from admin panel to local machine
- Periodic manual download or scripted pull
- Last resort if server itself has issues

**Restore:**
- Admin endpoint for `pg_restore` from uploaded or server-stored backup
- Requires confirmation step (destructive operation)

### Key Decisions
- **Content-level dedupe, not raw-bytes.** `pg_dump -Fc` output is non-deterministic (embedded timestamps, `\restrict` tokens), so we hash `pg_restore -f -` output with per-run-variable lines and the job log stripped. Identical DB state apart from the job log → identical hash, so download→upload round-trips idempotent.
- **Per-source dedupe policy.** Manual raises `DuplicateBackupError` (admin gets explicit feedback); cron + pre_restore silently return the existing dump so schedulers and restore snapshots don't accumulate identical files.
- **"Current" badge follows DB state, not restore history.** `.current_db.json` pointer is set by restore, or by ANY successful manual/cron/pre_restore create (whether the dump is unique or a dedupe hit — pg_dump captured live state, so the resulting dump IS live). Uploads NEVER move the pointer — uploaded bytes are external (could be any historical or third-party dump) and we have no way to verify they match the live DB. Deleting the pointed dump clears the pointer. The frontend pins the Current row to the top of the "Newest first" sort so a post-restore older dump stays salient.
- **Backup creation is async via the jobs table (commits 10–12 of v0.14.0).** Admin clicks Create → POST returns 202 with `job_uuid` → bell shows a queued stub (synchronously seeded via the `optimisticJobs` store) → worker dumps in the background → bell tracks `Dumping` → `Verifying backups` → `Applying retention` → `Done`. Restore stays synchronous on purpose — it's meant to be blocking (drops schema, terminates sessions, flips maintenance).
- **Pre-restore snapshot is automatic.** Every restore first dumps the live DB (also subject to dedupe).
- **Three retention pools, named dumps pinned on top (v0.14.6).** `apply_retention` splits into (1) **archival** manual+cron — 14-recent + latest-per-Sunday for 8 distinct Sundays (`_latest_per_sunday`, fixing the old `[:8]` slice that let several same-Sunday dumps eat every weekly slot) + most-recent-known-good; (2) **pre-restore** — relevance-based, NOT archival (a pre-restore's `created_at` is the restore moment and could fall on a Sunday, so it must never occupy an archival slot): keeps the snapshot tied to the current state + the 3 most-recent buffer, older ones age out; (3) **uploads** — 5-recent cap. Each pool's window slots are counted over the *un-named* subset so a non-empty admin `name` PINS a dump on top of a full rolling window (else 14 pinned dumps would evict every fresh nightly backup). `is_current` is pinned everywhere.
- **Rename = pin (v0.14.6).** `PATCH /admin/backups?filename=` sets/clears a sidecar `name`; non-empty pins against retention, blank unpins. Decoupled from the creation-time `label` (filename suffix) — `name` never touches the filename, so it allows spaces/case. Decision: no separate pin toggle; naming IS the pin (matches "named backups are not auto-deleted"). Rationale: forcing every pin to carry a name means a protected dump always records *why* it was kept — the admin can't accumulate anonymous pins and later forget the reason.
- **Nightly integrity re-verification (v0.14.6).** `reverify_backups` re-runs `pg_restore --list` across all dumps at the start of every backup job (before retention) and refreshes the sidecar `integrity`. Closes the v0.13.0 gap where the create-time flag was never re-checked and a bit-rotted dump kept listing `ok`. `--list` is TOC-only (sub-second/dump, size-independent), so it's cheap enough to run every night; the full-decompress check stays at create time. Ordered before retention so the "most recent known-good" pin can't crown a now-corrupt dump.
- **Restore link via sidecar + UI (v0.14.6).** A successful restore stamps the pre-restore snapshot's `restored_to=<restored dump>`; `list_backups` derives `previous_state` on the current row (the pre-restore whose `restored_to` matches the pointer). Chosen over encoding the link in the filename (filename is the identity used by pointer/restore/delete — fragile + length-limited). Surfaces as "Previous state saved as …" on the current row and "Snapshot of the state before restoring …" on the pre-restore.
- **Retention runs after every backup job, not cron-only.** Both manual and cron dispatcher paths end with `apply_retention()`. Without this, manual creates pile up indefinitely on installs where cron is disabled (empty `JOBS_CRON_TOKEN`) or rarely fires — the cron path was historically the only one wired to retention.
- **Single cron token + combined nightly endpoint (v0.14.0 late).** Originally three cron-authed endpoints with two bearer tokens (`BACKUP_CRON_TOKEN` for `/backups/auto`, `JOBS_CRON_TOKEN` for the two sweep schedulers). Consolidated to a single `JOBS_CRON_TOKEN` and added `POST /admin/jobs/schedule-nightly` that enqueues backup (immediate) + `update_sweep` (delayed) + Sunday-UTC-only `seasonal_sweep` (same delay). The weekday check lives in the endpoint so one Coolify scheduled task covers everything; the three single-purpose endpoints stay for ad-hoc triggers. Sunday-UTC is intentional — the existing seasonal cron already ran weekly Sunday, so piggybacking that day on the daily maintenance window keeps the user-visible banner pattern unchanged. Ordering between `update_sweep` and `seasonal_sweep` is FIFO-with-tie-on-not_before_at (worker picks one, runs it, then the other); the maintenance flag bounces sub-second between them which is acceptable for an admin-only system flow.
- **Maintenance mode during restore.** Process-wide in-memory flag; HTTP middleware 503s everything except `/` and `/health`, frontend bounces users to `/login?maintenance=1`. Single-worker assumption documented. Backup creation does NOT flip maintenance — `pg_dump` is read-only via MVCC, so user writes are safe during a dump window.
- **Password handling.** `PGPASSWORD` env var on the subprocess, never on the CLI.

### Planned
- **A dump before a re-embed, and the embedding model each dump's vectors came from.** When the boot probe finds a model change, take a labelled dump first, then re-embed: restoring it is the fast way back if the new model disappoints, beside redeploying the old image and letting the probe re-embed (slower, keeps every write since). The database records which model wrote its vectors — one row the re-embed updates — so every dump carries it, and the backup reads it from the dump the way it reads the Alembic revision, uploads included. A dump from another model reads `outdated`, so the self-heal dumps fresh after a model change as it does after a migration.

---

## Feature 9: Statistics & Analytics

### Scope: High-level for now — endless ideas, will detail iteratively

### Standard Graphs
- Watch history over time
- Genre distribution (what genres user watches most)
- Score distribution (histogram of user's ratings)
- Watch time stats (total, by genre, by year)
- Dropped rate by genre/studio
- Rating attribute distributions (pace, animation quality, etc.)

### Advanced Analytics (later iterations)
- HDBSCAN clustering over description embeddings — 2D map of all anime, highlight unexplored areas
- Production company analysis over embeddings
- Monthly pre-computed reports (if real-time reprocessing is too expensive)
- Pattern detection (genre rotation habits, seasonal preferences)

### Key Decisions
- Start with standard graphs, add advanced analytics incrementally
- May need pre-computed/cached results for expensive operations (clustering, embedding analysis)
- Statistics page is its own route, user-specific data only

---

## Feature 10: Get-Started Page

### Concept
- Mandatory onboarding flow — forced on first login, user must complete it before accessing the app
- Serves as tutorial + initial settings configuration
- User sets: theme, name language, rating step, spoiler protection, default search view
- Brief walkthrough of key features (search, ratings, watchlist)

---

## Feature 11: Home Page Design

*Visual design and layout — separate from functional home page sections (Feature 5c)*

---

## Feature 12: Sharing ✓ shipped (v0.15.2)

### Concept
Let a user show a friend an anime — how they rated it, or just what it is — over whatever messenger they already use.

### Key Decisions
- **An image, not a share link.** A hosted share page is the obvious design and was rejected: a temporary link expires (so the thing you sent your friend rots), and a permanent one is a public endpoint that can be enumerated or scraped to harvest users' rating data. A PNG the user saves is permanent, works in every messenger, and needs no public surface, no stored share state, and no expiry policy.
- **A purpose-built card, not a screenshot of the page.** The export is a fixed 1080×1350 portrait composition — the aspect messengers show uncropped. Screenshotting the page would inherit its responsive layout, so the same rating would export differently from a phone than from a desktop.
- **Themed, and built from the app's own components.** The card is the app's visual sandwich (themed page gradient behind a white elevated card), which is *why* the on-page quality radar and descriptive pills can be reused verbatim — their colours are already tuned for that white surface. One implementation, so the card and the page can't drift.
- **Frontend-only.** No endpoint, no migration, no stored state. MAL's CDN serves `Access-Control-Allow-Origin: *`, which was the open question — it means a cover can be inlined into the capture without tainting the canvas, so the image proxy this would otherwise have needed doesn't exist. Everything else the card shows is already in page state.
- **Save + native share sheet; no clipboard copy.** On mobile the OS picker hands the PNG straight to WhatsApp/Signal/Telegram, which is the actual goal; download is the universal fallback. Clipboard copy was considered and dropped as redundant.
- **Notes are never on the card.** A rating note is the most personal field and can carry spoilers — sharing a score and attribute profile is a different act from publishing your write-up.
- **A one-entry anime is shown as that entry.** For a film or single-season show, its own type and runtime say more than a "1/1 main media" breakdown, so the anime card borrows the media-grain wording. "One entry" counts only *aired* media, so an announced sequel can't flip a film into the franchise shape.
- **Not-yet-aired media are invisible to the card.** They can't be rated, so counting an announced sequel in the breakdown would make a fully-watched franchise read as unfinished.
- **The card shows the whole attribute profile, marking what's unrated** (greyed pills, a bare radar web) rather than omitting it — an image travels without the app around it, so a missing axis would be indistinguishable from an axis that doesn't exist. This is the one place the card deliberately diverges from the page, which hides an empty Attribute Summary entirely.
- **A second "info" card for anything unrated**, showing catalog facts and the synopsis where the rating card puts the radar. Recommending a show you *haven't* watched is a large part of what sharing is for, and it's the only card a guest can ever produce — so the variant is chosen by whether a rating exists, never by account type, and the button is never disabled for lack of one. Rated users get a toggle. Same shell for both, so two exports of the same app can't read as two products. The `--`-for-missing rule follows the attribute decision above for the same reason.
- **Spoiler protection does not gate sharing.** Asking to share is asking to see — the card can't spoil a show the user just requested a description of.

---

## Milestone & Issue Organization

### Version Roadmap

One row per release, saying what shipped — not why, and never with a measurement
in it. The reasoning and the numbers live in that release's compound-doc, indexed
in [compound-docs/INDEX.md](../compound-docs/INDEX.md). `/update-docs` owns the
length target.

| Version | Scope | Notes |
|---|---|---|
| **v0.9.0** | ✓ Ratings backend + rating enums/migration + DAO optimization | Pure backend. Lock DB schema for ratings. Clean up DAO query patterns (single-queries) while touching this layer. |
| **v0.10.0** | ✓ Media detail page + rating UI | First visible ratings. Rating modal/popup. Media page with full info + link to anime (anime page not yet built). |
| **v0.11.0** | ✓ Anime-level search + anime detail page | Aggregated search as default. Anime↔media navigation loop complete. View toggle (anime/media). View-type-aware filter options. |
| **v0.12.0** | ✓ User settings + user page UI + data export + admin + account deletion | Settings table, theme system (app color + hero pic via `@property`/`var()` indirection), rating step, name language, spoiler protection. Flat media-level data export (ratings + watchlist + catalog info per media, respects name_language, dated filename). Token expiry dialog. Registration page. Guest account. Admin page for registration token management. Account deletion with glass crack UX, password confirmation, DB cascade (SET NULL on registration tokens). |
| **v0.13.0** | ✓ Deployment (Coolify) + switch to bun + CI image builds + DB backup/restore | Deployment-ready: Coolify config for db/frontend/backend services. Switch frontend from npm to bun. Build images in GitHub Actions → push to ghcr.io → Coolify pulls (VM too small for on-host bun/SvelteKit build). pg_dump backup system (automated + local download). Prerequisite for content pipeline cron jobs. |
| **v0.14.0** | ✓ Content pipeline (scraper jobs, dedup, updates, seasonal) | User-triggered scraping with job tracking. Automated daily/weekly updates. Seasonal scraping. Dedup + admin merge candidates. Maintenance mode + sticky banner. Combined nightly cron endpoint (backup + update_sweep + Sunday seasonal_sweep). |
| **v0.14.1** | ✓ Search & data fixes (relation classifier redesign) | Two-pass relation classifier (BFS captures edges; pure-function classifier picks anchor + classifies). `AlternativeVersion` type for retellings (Eva Rebuild). `MediaRelationEdges` sidecar persists edges so bridge edges activate on later merges. Substance gate demotes weak Mains. Merge survivor reclassification + per-pair preview. Title-search ranking (substring + pg_trgm bonus). Season-suffix stripping on umbrella names. |
| **v0.14.2** | ✓ Split candidates + sweep & scrape stability | Third detection pass: admin-reviewed split candidates for disjoint franchise chains under one anime row (media UUIDs preserved so ratings stay attached). Strict WALK/TERMINAL BFS prevents cross-franchise contamination. Sweep refreshes non-volatile metadata + genre/studio drift. Dev DB helper scripts under `phsar/scripts/`. CLAUDE.md split per-tree. |
| **v0.14.3** | ✓ Admin page rework + detail-page UX | `/admin` restructured around a `?tab=` switcher (Overview / Jobs Log / Curation). Overview stats + paginated Jobs Log with filters and seasonal-sweep child clustering. Pending merge/split candidates surface in the admin bell. Related-media carousel chronological + "you are here" marker. "Back to library" nav origin. 50/day `user_scrape` cap. |
| **v0.14.4** | ✓ Merge-candidate detector fix (sidecar-as-truth) | `media_relation_edges` becomes the single source of truth for the `relation_link` merge signal; all three trigger sites (save / sweep / backfill) converge through one DAO query. Allowlist tightened to strong-link relations. Backfill runs the relation_link sweep so Evangelion-shape pairs (NGE TV ↔ Rebuild Movies) surface. |
| **v0.14.5** | ✓ Sweep observability (per-job detail page, relaxed drift apply) | `update_sweep` writes a v3 `result_summary` auditable via a new `/admin/jobs/[uuid]` detail page. Genre/studio drift auto-applies (audit log is the rollback path); unknown genre tags surface as an amber Jobs Log tint. Per-kind `jobs.version` registry + `make_job()` so shape changes don't break historical rows. JobWorker hardened against stranded `running` jobs. |
| **v0.14.6** | ✓ Backup retention, naming & restore-link | Retention reworked into three pools (archival / pre-restore / uploads). Admin can rename a backup to pin it against auto-deletion. Restore links the pre-restore snapshot to the restored dump. Nightly job re-verifies every dump's integrity. Metadata in `.meta.json` sidecars — no migration. |
| **v0.14.7** | ✓ Little fixes | Sweep step-1 MAL-failure logging (`result_summary` v4). Not-yet-aired sequels stay Main via a provisional substance pass. Spoiler-cache recompute scoped per-anime instead of whole-catalog; guests dropped from the cache. |
| **v0.14.8** | ✓ Media-level update sweep | Nightly sweep refreshes individually-due media, not whole anime (`result_summary` v5, media-grained counters). Two-clock model (MediaFreshness refresh / AnimeFreshness probe). SweepTiersCard anime/media toggle. |
| **v0.14.9** | ✓ Cleanup sweep | Themed Tooltip component. Admin "Dismissed decisions" history with delete-to-resurface. Per-check stabilizing breakdown, threshold lowered to 3. Probe-attached media persisted (`result_summary` v6) + job-detail audit polish. "Back to job" nav origin. |
| **v0.14.10** | ✓ Ratings quality-of-life upgrades | `WatchStatus` enum (completed / on-hold / dropped) replacing the `dropped` boolean — on-hold distinguished for a future "continue watching" surface. Rewatch tracking: per-event watch log keyed to (user, media) + derived `watched_count`, opt-in delete cascade. Admin story-complete flag (1:1 `anime_completion` sidecar) on a new admin Completion tab + emerald "Story Complete" badge on the anime page. |
| **v0.14.11** | ✓ Final detail/ratings QoL upgrades | Curation candidate cards open the anime page same-tab (+ "Back to curation"); story-completion unmark guarded by a click-to-arm confirm. Studio badges link to a studio-filtered search; genre badges gain DB-description tooltips. Vote-weighted MAL-score "Top N%" percentile chip (`score_top_percent`) on the anime/media pages. Rating-consistency helper in RatingCard — a live 2-above/2-below "how you rated similar titles" panel (`GET /ratings/scores`). |
| **v0.14.12** | ✓ Ratings page (anime-level list + statistics) | New `/ratings` page replacing the `/statistics` placeholder: anime-level list as a score-band cover grid or sortable table, with genre/season/age filters, plus ECharts statistics covering score distribution, You-vs-MAL alignment, genre/studio breakdowns and watch-time trends. All client-side off one wide `/ratings/scores` projection — no per-user stats endpoint and no scipy. `SegmentedControl` extracted. |
| **v0.14.13** | ✓ Ratings & reliability bug-fixes | Rating UX: `AttributeSelect`/`RatingNeighbors` shared across single and bulk, actual-watch-time stats for every watch status, guards for not-yet-aired media. Search: case-folded embeddings make it case-insensitive; scraper waivers for popular short-form shows. Reliability: `update_sweep` gains a circuit breaker so a total MAL outage aborts the run instead of holding maintenance for hours. |
| **v0.14.14** | ✓ Scrape API migration: Jikan → official MyAnimeList API v2 | `jikan_scraper`→`mal_scraper` on `api.myanimelist.net/v2`: header auth, one call per node, and a value-translation layer that keeps the DB enums, indexes and filters stable. Search roots are re-fetched via detail because MAL's `q=` omits `related_anime` and fragments franchises. Anime MAL score now averages over the main story only, not every media. |
| **v0.15.0** | ✓ Watchlist backend + UI | Per-user watchlist reworked to one list (tag) per entry — the `WatchlistTag` junction dropped — plus an immutable default list and a 1–3 priority. New `/watchlist` page: entries view with grain toggle, priority-band grid and sortable table, and list management. Colored bookmarks wherever a media or anime shows. Deliberately does not touch the spoiler frontier: want-to-watch is not watched. |
| **v0.15.1** | ✓ Watchlist analytics + ratings ↔ watchlist coupling + upcoming sweep | Watchlist **Statistics** subtab and an admin Overview card. Rating or rewatching a listed media offers an inline remove-from-watchlist toggle; `/ratings` gains the anime/media grain toggle. New `upcoming_sweep` JobKind reuses the seasonal dispatcher to pre-scrape the next season. |
| **v0.15.2** | ✓ Shareable cards | A share icon on the anime and media heroes opens a dialog holding a generated 1080×1350 PNG on the active theme's gradient. Two variants off one shell, picked by whether the title is rated: the rating card, and an info card for anything unrated — which is also every guest. An image rather than a hosted link, so nothing expires and no public endpoint exposes users' ratings. Frontend-only. |
| **v0.15.3** | ✓ Quality-of-life upgrades + little fixes | Jobs Log detail cells for the sweep and restore kinds, with `payloadSummary` extracted and tested. Ratings stats gain a **Categories** subtab (season and age-rating breakdowns) and steadier chart behaviour. Sweep gains a 180-day archival tier splitting the long tail. Backups record the Alembic revision they carry, so a schema-stale dump stops reading as restorable. |
| **v0.15.4** | ✓ Efficiency improvements + Claude Code setup | Every change measured against a dev DB restored from a prod dump. Query and payload work across search, admin stats and the wide list endpoints: dead and PK-duplicating indexes dropped, `alembic check` in CI, gzip, flat projections. Frontend fetches gained caching and visibility gating. Separately, the pre-commit review pipeline became a `PreToolUse` hook with its own tests, and every documented fact was given a single owner. |
| **v0.15.5** | ✓ Quality-of-life upgrades | Signing in after an involuntary exit lands where you were; returning from a detail page centres the card you clicked. The watchlist gains a per-anime **readiness** verdict and a **watchtime** filter, with the runtime on every card. Attribute pills aggregate per attribute; air dates become `Date` columns; the share sheet offers a deep link. Admin gains a **delete-candidates** queue for entries MAL removed or that never found an audience, and job details rank changes by what drifted. |
| **v0.15.6** | ✓ Test & CI setup + rated coverage | Workflows scope a push to what it touched and keep PRs whole, gaining a frontend build and the commit-gate suite; models move to SQLAlchemy 2.0 `Mapped[]` with mypy in CI. New **rated coverage** marks how much of an anime you have rated on search and `/ratings` cards. The anime bookmark gains an **update** mode: a whole anime changes list or priority in one step, keeping its notes. Animation quality's floor reads "low". |
| **v0.15.7** | ✓ Original source | MAL's original source joins the search filters, both detail heroes (linking to search, like studios), the ratings Categories, watchlist statistics, the share card and the export. Source and age rating are stored as closed enums, source in Title Case; an unmapped MAL code is stored empty and flagged amber in the Jobs Log and job details. Studios list most frequent first, and curation highlights the studios a merge pair shares. |
| **v0.16.0** | ✓ Search engine | Title search becomes a fuzzy substring filter over every title variant; description search ranks literal hits first; sorts, a result limit, and new filters (an announced main story, top N%, any/all genres and studios, your rated state, watchlisted). Queries are stripped where they enter, and titles no longer get an embedding of their own. |
| **v0.16.1** | ✓ Search UI | Title / Description / My notes search modes, a sort control, a filter sheet with active-filter chips and the new filters; slider reload fixes; a dropdown tap-through fix, status-aware watchlist removal on the rating form, and a manual season target for the seasonal sweep. |
| **v0.16.2** | ✓ Browse + News | Carousel definitions in the DB with a resolver and seeded core rows; the Browse page and its News tab; a see-all page, also reached from search. JWT signing and verification move from python-jose to PyJWT. |
| **v0.16.3** | ✓ Home + Discover | Home rows Lucky find and New to the catalogue replace two placeholders; seasonal hero art (Halloween); a Discover tab whose wheel draws each user one themed mood a day, cut to with a full-screen reveal; a To-anime link on the media page; paging arrows on every sideways row. |
| **v0.16.4** | ✓ Responsive pass | Every page on a phone and at the widest layout; an In / Not in toggle on the watchlist's Lists filter; tooltips that open on a tap, and ⓘ explanations on the watchlist filters and settings; search results kept across a detail detour; the sweep card's nightly load against its cap; Future Shock's reveal is a UFO that beams its title down; genre filter groups (Any/All, Without, OR or AND between groups), which keep a Discover mood's rows from repeating each other. |
| **v0.16.5** | ✓ Galaxy | Browse's parked Galaxy tab (Feature 5b): a 2D map of the catalogue. Search moves to multilingual-e5-small, which finds Japanese and translated queries far better. Search and the map filter by your own score and your top N%. The weekly sweep cycle narrows to three years. |
| **v0.16.6** | ✓ Recommended | Shit You Might Dig, first on Home: a per-user ranking of what to start next, each tile saying why. Search sorts by it (For you) and filters to what it recommends (Recommended only). Settings gets a Recommendations tab: where your rating history starts, and whether hot anime are recommended. The admin Overview shows its nightly audit: drift, watch-through and the priors. |
| **v0.16.7** | ✓ Security & toolchain refresh | SvelteKit 3 with Vite 8 and Node 26, closing the open Kit advisories; lib modules through `#lib`, every import naming its file; a frontend image without `node_modules` that refuses to start without its API URL; a patched backend image on a hashed Python lock, argon2 without passlib; our own database image; actions pinned by SHA, lockfiles and images scanned. |
| **v0.16.8** | ✓ Small fixes | Safari 17.4 is the browser floor; Python locks skip releases under a week old, `bun.lock` v2; backups: cancels stop subprocesses, a failed restore rolls back whole, the card shows one running, dedupe ignores the job log; null, not a 404, for unrated or unlisted media; no guest request that can only 403; bookmarks name their lists; galaxy fixes and colourings; Latest aired by finish date; ids in the query; reads time out; polls pause when hidden; a can't-reach banner; readable 500s; downloads show progress. |
| **v0.16.9** | Small fixes (v2) | Recommender, bookmarks and finales; Fresh and Latest aired read the main story and its finale, and the sweep checks airing media first; Not yet aired keeps any entry still to air, With sequels replaces Upcoming continuation, and the sweep clears a date MAL withdraws; an entry MAL gives only a year reads as that year, not as its January; desktop Safari blurs the navbar again; a session ends 6 hours after its login; a content security policy blocks injected scripts and embedding; a search link is one word a chat app links whole. |
| **v0.17.0** | Guest accounts | A rework of the guest account logic. |
| **v0.17.1** | Get-started page | The onboarding page (Feature 10). |
| **v0.18.0+** | Backlog: advanced analytics, advanced recommendations, achievements | Heavy/precomputed analytics beyond v0.14.12's client-side stats: embedding/taste clustering (HDBSCAN), production-company deep-dives, monthly pre-computed reports, and a true watch-history time series from the `watch_event` table (actual watch moments + rewatches, vs v0.14.12's `created_at` proxy). Pattern prediction, "love it or hate it", an achievements system with titles. Unordered; any of it may come earlier. |

Parked, unscheduled: personalisation (per-carousel refinement toggles; pinning a search to Browse as a custom carousel) and streaming availability (a country and the user's services in settings; an "available for me" refinement).

Planned, unscheduled, after 15 January 2027: Python 3.14 with the ML stack (every pin whose bump re-embeds the catalogue or refits the galaxy map), SQLAlchemy 2.1, pgvector 0.5, `StrEnum` and the deprecated names, as a version of its own followed by the `remeasure-embeddings` skill ([what each needs](../compound-docs/2026-12-22-v0.16.9-small-fixes.md)).

### Key Dependencies
- v0.10.0 (media pages) depends on v0.9.0 (ratings backend)
- v0.11.0 (anime search) depends on v0.10.0 (media pages exist to link to)
- v0.13.0 (deployment) must come before v0.14.0 (content pipeline needs Coolify cron)
- v0.15.0 (watchlist) depends on v0.11.0 (anime/media pages for navigation)
- v0.16.2 (browse) depends on v0.16.0 (the search params its carousels run on) + v0.15.0 (watchlist) + v0.9.0 (ratings) for section data
- v0.14.12 (ratings page + client-side statistics) depends on v0.9.0 (ratings data)
- Advanced analytics (v0.18.0+) depends on v0.14.12 (the client-side stats it deepens) + v0.9.0 (ratings data)
