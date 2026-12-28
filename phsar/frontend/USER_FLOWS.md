# User Flows — behaviour specification

What the PHSAR frontend does from the user's side: what each page shows, what each
control does, and which endpoints the frontend calls. Why it is built that way lives
with the code — this side is the observable behaviour.

**How much to trust it.** §13's endpoint table is checked against the app's real route
table by `phsar/tests/routers/test_user_flows_endpoints.py`: the table is still there,
every row still parses, and every row names a route the app actually serves. It is **not**
checked for completeness — whether an endpoint is frontend-consumed is not something the
route table knows, so a new call site can go undocumented here without failing anything.
The behavioural sections are **not** systematically verified against source. Spot-checking
finds most claims accurate and a minority wrong, concentrated in the longest sections (§6,
§7, §12). So: reliable for orientation, and worth confirming against the source before you
rely on a specific claim — then correct it here, and narrow this note as sections get checked.

---

## 1. Authentication

### 1.1 Login
- User sees a centered card with username/password fields and a "Login" button
- Page background is a themed light-to-deep gradient matching the active theme (purple / red / blue / green), driven by the theme class pre-applied from localStorage by the FOUC script in `app.html`
- Submitting the form POSTs credentials to `/auth/login` (URL-encoded)
- On success: token is stored in localStorage, and the user lands on the URL's `?next=` when it carries a valid one, otherwise `/`. The navigation **replaces** the history entry, so browser-back from the restored page doesn't return to the form. The loading screen holds until the user's settings load, so the first page already shows their theme
- `next` is only honoured when it resolves to a **same-origin** path and isn't one of the pages that ask for credentials or the liveness endpoint (`/login`, `/register`, `/health`), however it spells them. A value that would leave the site is discarded and the user goes to `/`
- A `next` no route matches counts as no `next`: no line on the card, a plain Register link, and the user lands on `/`. So `?next=quark` goes home, while a parameterised route such as `/browse/<key>` round-trips like any other
- The home page is never captured — a redirect from `/` produces a bare `/login`
- When `next` is present the card shows a line above the form naming the destination ("After signing in you'll be taken to your watchlist."), derived from the pathname, so a route it doesn't name reads "the page you opened" — a Browse row's see-all reads "a list on the browse page". The Register link carries `next` across
- On invalid credentials: error message appears below the form in red
- On network error: "An unexpected error occurred." message appears
- While submitting: button shows "Logging in..." and is disabled

### 1.2 Auth Guard
- Navigating to any route except `/login` without a token redirects to `/login?next=<the attempted path and query>`. The query string travels too, so a detail page comes back with its `uuid`, a search with its token, and a section with its `?tab=` — and the `from` marker means the back button is there on arrival
- The guard decides locally and synchronously, from the token's own `exp` claim — it must not make a request. SvelteKit re-runs the root load on *any* URL change (including `?tab=` switches) and `preload-data="hover"` runs it on hover, so a request here would sit in front of every navigation and every link hover
- A token that is missing, expired or unparseable is cleared from localStorage and the user is redirected to `/login`
- The server stays authoritative: every API call the page then makes rejects a bad token, and the JWT is signed so `exp` can't be forged. Expiry *during* a session is the session tick's job (1.6), not the guard's
- A 401 on any *other* in-app API call is **not** globally redirected. The caller handles it instead (the JobBell silently stops polling), and the user stays on the page. `lib/api.ts` argues the choice at the throw site

### 1.3 Logout
- Clicking "Logout" in the NavBar dropdown clears the token immediately, shows a ~1.5s themed sakura-ring loading screen as a soft transition, then redirects to a **bare** `/login`, dropping the resume stash (1.3a)
- Involuntary logouts (maintenance 503, account deletion) skip the animation and redirect instantly. A session that runs out (1.6) instead shows the "Session Expired" dialog first, then runs the same animated logout when the user clicks "Log in" — that one **does** carry `next` and a stash. Account deletion carries neither

### 1.3a Returning to where you were
- Every involuntary exit captures the current URL as `?next=` and, where a user can be identified from the token, stashes the `/ratings` + `/watchlist` filter state under the sessionStorage key `phsar.resume`. The two "Sign in" empty-state buttons (8, 9) capture the route only
- The stash is applied on the next login only when **the same user** returns within **3 hours** in **the same tab**, and is removed on read whatever the outcome
- A stash owned by somebody else sends the user to `/` instead of the captured page. One that is merely too old keeps the route and drops only the filters, so a shared link still works the next day

### 1.4 Token Persistence
- Token is stored in and loaded from localStorage
- Closing and reopening the browser keeps the user logged in until the session runs out (1.6) or the token is invalidated

### 1.5 Maintenance Mode
- **Sticky pre-warning banner.** A yellow `Notice` card sits in a sticky container at the top of every page (including `/login` and `/register`), pinned alongside the navbar so scrolling the page keeps both visible. Renders only when a maintenance window is upcoming or active.
  - Polls `GET /maintenance/status` every 30s, or every 5s while the server can't be reached (14) (`POLL_MS` in `lib/utils/poll.svelte.ts` says why), and not while the page is hidden: returning to it checks at once once its delay has passed. The component says why it skips the API client's response handling.
  - Also subscribes to the auth `token` store and to a shared `maintenanceRefresh` bump signal — any login/logout transition AND any 503-with-maintenance response triggers an immediate refetch, or one straight after a check in flight, so the banner reacts in milliseconds rather than waiting for the next 30s poll.
  - When `scheduled_at` is within 30 min: "Scheduled maintenance starts in ~N minutes — pause your current episode." (singular "minute" at exactly 1).
  - When `active` is true: "Maintenance in progress. Please try again later."
  - When neither: banner is hidden.
- **Mid-window redirect.** When the backend returns 503 with `{maintenance: true}` on *any other* request, the API client clears the token, bumps `maintenanceRefresh` so the global banner refetches state immediately, and hard-navigates to `/login` (when the user wasn't already there) carrying `?next=` and a resume stash (1.3a) — the window is short, so the page the user was on is worth coming back to.
- **/login during a maintenance window.** The form has no inline maintenance message — the global sticky banner above the navbar conveys the state. A 503 from `/auth/login` is silently swallowed by the form's catch (no error text, no submit-disable); the user can retry once the global banner clears.

### 1.6 Session idle timeout (sliding session)
- The JWT lives 10 minutes and acts as an **idle clock**. While you interact with the app (mouse / keyboard / scroll / touch), the token is silently refreshed in the background (`POST /auth/refresh`), up to the cap below.
- After ~7 minutes of no interaction, a yellow countdown banner appears in the sticky header (above the maintenance banner): `"You'll be signed out in m:ss due to inactivity — click your mouse to stay signed in."`, ticking down over the final 3 minutes. Any activity refreshes the token and dismisses the banner.
- If you stay idle to 0:00, the blocking "Session Expired" dialog appears; clicking "Log in" runs the sakura-ring transition back to `/login`.
- **Cap:** the first refresh 6 hours or more after the login is refused, so an active user gets the same "Session Expired" dialog, without a countdown. Unsaved input on the page is lost.
- The dialog opens above any other open dialog and takes keyboard focus itself, so a Space or Enter meant for the page doesn't press "Log in".
- **Multi-tab:** refreshing the token in one tab propagates to the others (a `storage` event), so a background tab won't log you out while another tab is active.
- A backgrounded or slept tab re-checks when it becomes visible again — if the token already lapsed it shows the expired dialog immediately rather than waiting.

---

## 2. Navigation

### 2.1 NavBar
- Sticky bar at the top of every page except the auth pages, `/login` and `/register` (sits inside a sticky wrapper shared with `MaintenanceBanner` — see 1.5)
- Left: the logo linking to `/`, with the "PHSAR" wordmark beside it except on a phone, then "Browse", "Ratings" and "Watchlist". The section you are in — its own sub-pages included — shows in the theme colour; a detail page belongs to none
- Right (when authenticated):
  - **JobBell** (bell icon next to the user button): polls `GET /jobs/mine` every second while any of your jobs is queued/running, 30s when idle, switching pace as soon as a job turns up or ends. It polls nothing while the page is hidden; returning to it fetches at once once the delay has passed, so a job that ended meanwhile toasts on return. A `jobsRefresh` bump refetches at once, or straight after a fetch in flight. Badge count surfaces session-scoped active jobs PLUS unseen-completed jobs since the tab opened (`bellLoginAt` + `bellSeenJobs` set in sessionStorage; cleared on every logout transition via `clearBellSession()` so a relogin in the same tab doesn't inherit the previous session). **Opening the dropdown acknowledges every visible job — including still-running ones — so the badge clears even while a job is fetching**; the completion toast below announces the result afterward. Clicking opens a dropdown listing up to 5 entries (active + recently-finished); a "+N more in your library activity" tail links to `/library/add`. Opening focuses the dropdown panel, not its first row, so no row shows a focus ring until you Tab into the rows. Rendering is JobKind-aware:
    - `user_scrape`: `Add: "<query>"`, stage Fetching → Saving → Done with `items_done/items_total` progress. On succeeded: `Added to your library` substext and the **whole row is a link to `/library/add`** (chevron affordance; dropdown closes on click).
    - `backup`: `Backup`, Database icon for the queued state (vs the default Bell), stage Dumping → Verifying backups → Applying retention → Done. On succeeded: `Backup ready (12.4 MB)` substext (using `formatBytes`), or `Matched an existing backup` when the create deduped against an existing dump; the succeeded row **links to `/admin?tab=backups`** (chevron affordance).
    - Failed rows show a friendly error + retry button (never a link). Retry is hidden when `result_summary.retryable === false` (a permanent failure). Backup-specific error categories (`backup_disk_full`, `backup_corrupt`) render friendly copy instead of the raw stderr — both stay retryable so admin can free space or re-run. While one retry is in flight, every retry button in the dropdown is disabled. Bell stops polling on 401 (token dead).
    - **Completion toast** (v0.14.13): when an `user_scrape` or `backup` job you were watching finishes, a toast slides in from the top — **green** on success (`Added "<query>" to your library.` / `Backup completed.`), **red** on failure (`Couldn't add "<query>".` / `Backup failed.`). It fires only on a live active→finished transition (jobs already finished when the tab opened don't toast), and restore/sweep jobs never toast. The toast is the single global one (`ToastHost` in the layout), so the `/library/add` enqueue toast and this completion toast never stack.
    - Optimistic-stub pattern: when the BackupsCard `Create backup` button POSTs, the card pushes a `queued` row into the `optimisticJobs` store with the returned `job_uuid` so the bell renders it instantly without waiting for the next poll. The next `/jobs/mine` fetch reconciles it (UUID match) and replaces the stub with the real row.
    - **Admin pinned reminder**: when the user role is `admin`, the bell also polls `GET /admin/curation/pending-counts` each tick. If any queue has pending rows the dropdown renders a non-dismissible row at the top (Settings icon, "Admin tasks" title, a "N merges, M deletions pending" detail listing only the non-empty kinds, chevron-right) linking to `/admin?tab=curation`. The row hover-tints (no idle background) and sits flush against the top corner — `DropdownMenu.Content` is `p-0 overflow-hidden`. The badge contribution counts as "unseen" via the same session-scoped acknowledgment as jobs: `unseenCuration = max(0, totalPending − BELL_CURATION_SEEN_KEY)`. Opening the dropdown snapshots `totalPending` into the sessionStorage key (so the badge clears); resolving a candidate that drops `totalPending` below the snapshot clamps the snapshot down too, so a later-arriving candidate that brings total back up still re-bumps the badge.
    - **Auto-refresh on curation actions**: the bell subscribes to `curationRefresh` (12.5) via `onBump` and refetches the pending counts at once, or straight after a fetch in flight — same pattern as `jobsRefresh` / `catalogueChanged`.
  - User button (first letter of username) toggling a dropdown with:
    - User Settings → `/settings`
    - Admin → `/admin` (visible only to admin role)
    - Getting Started → `/getting-started`
    - Logout (red) → clears token, redirects to `/login`

### 2.2 Version Footer
- Small muted text at the bottom of every page showing the deployed version, except on the auth pages (2.1).
- When the value looks like a version tag (`v0.13.0`), it's a link to the matching GitHub release; otherwise it's plain text (e.g. `dev` locally).
- Sourced from `PUBLIC_APP_VERSION` at the node runtime.

### 2.3 Route Structure
| Route | Page | Auth Required |
|-------|------|---------------|
| `/` | Home: hero banner, search bar, rows of anime (see 3) | Yes |
| `/login?next=<path>` | Login form; optional validated post-login destination (1.1) | No |
| `/register?next=<path>` | Registration form (requires token); `next` carried over from the login link | No |
| `/browse?tab=news\|discover\|galaxy` | Browse: rows of anime (`news`, default) + the day's mood of anime (`discover`, 3c) + the map of every anime (`galaxy`, 3d) | Yes |
| `/browse/<key>` | A Browse row's see-all (3b) | Yes |
| `/search?q=<token>` | Search results (anime or media view) | Yes |
| `/search/all?q=<token>` | A search's see-all, past the 50 the search shows (3b); bare `/search/all` for the default search | Yes |
| `/anime?uuid=<uuid>` | Anime detail (aggregated metadata + media table) | Yes |
| `/media?uuid=<uuid>` | Media detail + rating | Yes |
| `/ratings?tab=ratings\|stats` | Your ratings: anime-level list (`ratings`, default) + ECharts statistics (`stats`) | Yes |
| `/watchlist?tab=watchlists\|tags` | Your watchlist: entries view (`watchlists`, default) + list (tag) management (`tags`) | Yes (not available to restricted users) |
| `/settings?tab=general\|recommendations` | Your settings: preferences and account (`general`, default) + what recommendations learn from (`recommendations`, 10.4) | Yes |
| `/library/add` | Add anime via MAL query + recent additions panel | Yes (form disabled for restricted users) |
| `/admin` | Admin sections behind a `?tab=` switcher (Overview / Jobs Log / Tokens / Curation / Completion / Backups) | Yes (admin) |
| `/admin/jobs?uuid=<uuid>` | Per-job inspection page for update_sweep v2+ rows (per-media field diffs, umbrella reclassifications) and recommender_refresh rows (the users it refreshed, the ones it failed for, and its audit) | Yes (admin) |
| `/getting-started` | (placeholder) | Yes |

---

## 3. Home Page

- **Hero banner** (InfoDiashow): Full-width rounded card showing the active theme's character pic as background (`object-cover`, per-theme focal point), taller from 1536px wide so the art keeps its framing. A subtle bottom-up dark scrim (for legibility only, no color cast over the art) anchors the "Current Season" label and season name (e.g., "Spring 2026") bottom-left with a soft drop shadow. Pic updates reactively when the user changes theme. From 1 to 31 October every theme shows its Halloween version instead, each cropped at its own focal point.
- The search bar (4.2) — the same query box, mode pills and filter sheet as the search page; submitting or applying goes to `/search`
- Rows that work as Browse's do (3a), see-all included:
  - **Shit You Might Dig** — your recommendations: the anime your own ranking recommends starting next, best first, each tile's dot saying why (3a). A pencil beside the title opens Settings → Recommendations (10.4). Its see-all holds every anime it recommends, and can be re-sorted. Besides 3a's reloads, it reloads after you change a recommendation setting.
  - **Lucky find** — top 75% of what you haven't rated or are still watching, in the day's shuffle.
  - **New to the catalogue** — top 75%, newest added first.
  - The rows stay loaded across leaving Home and coming back. They reload on a new day (UTC) and when the catalogue changes — though another user's scrape shows only after a page reload.

---

## 3a. Browse Page

`/browse` has a **News** tab (default), a **Discover** tab (3c) and a **Galaxy** tab (3d).

**News** is a column of rows in the order the backend lays them out, each a saved search of up to 25 anime:
- A row loads when you scroll near it, showing a skeleton until then, and eases to its new height rather than jumping the page below. An empty one shows a "Nothing here right now" note; where the row narrows by default, the note names **See all** as the place to switch a filter off.
- A row whose default Top 50% leaves fewer than 35 anime shows Top 75% instead.
- The row's title, and a **See all** tile ending the row, open the row's see-all page (3b). A row pinned to one season names it in a pill beside the title ("Fall 2026"), which wraps below the title when the row is too narrow.
- The row scrolls sideways (snapping per tile). On a mouse or trackpad, round arrows page it by about a screen width and appear only where there is more to scroll.
- A row that needs your own ratings or watchlist shows a **guest** a card saying guest accounts have neither; the rest load. A row that only leaves out what you have rated or listed runs for a guest over everything (Lucky find).
- Coming back from an anime or media page shows the rows already loaded, without reloading them. They load afresh after leaving Browse for any other page, and whenever Home's do (3); a row built from your ratings or watchlist also reloads after you change either.

**Tiles:** cover, title, the watchlist bookmark and its tooltip (as in 5.1 and 5.2), and the rated-coverage marking of 5.3 as an outline, gold and obsidian also tinting the title area. Under the title, one line shows the value the row is ordered by — e.g. "Announced Oct 10", a season, a vote count, the score behind a star. Under Latest aired a row placed by a season airing now reads "Finale Dec 25" — MAL's end date, shown like a finish date below once it has passed — or "Airing" when nothing dated places it, on a green footer unless gold or obsidian tints it; a row placed by a finish reads "Finished Dec 12" (with the year when it isn't this one, and only month and year for a 1st, a date MAL may have padded; "Finished 2011" when MAL gives only the year); else the announced season, a year alone ("2027") or "TBA". Under the newest-announcement order, a tile names the announcement's type on its cover ("Movie") when it isn't the kind the rest of the main story mostly is (a movie announced for a TV show). Under your recommendations' order (For you, 4.3) a dot top-left on the cover says why the anime is there. A recommended anime's dot is a pie of the kinds of reason lifting it, each in its own colour, clockwise from the top and largest first, each sized by its share. A kind with only a small share is left out, so one strong reason fills the dot. A ranked anime's dot is grey, and so is a hot one's while your hot level holds it back (10.4); a not-recommended one's is red. Its tooltip opens with the verdict ("Recommended because", "Ranked by", "Not recommended because", or "Hot: ranked after the rest, as your settings ask"), followed, when the anime reads hot, by why: a green "Airing" badge, a blue "Due next season" one, or both, which move under the verdict together when they don't fit beside it. Below that, a row per reason: a mark in its kind's colour, the reason's name, what it names, and its multiplier, green when it lifts and red when it pulls down. A recommended anime's rows follow its pie, then what pulls it down; a not-recommended one's lead with what pulls it down. A reason that turns on when you last picked one like it adds a line in muted text saying when, in anime, beside the timing's own multiplier. The row then shows the rest, so the two multiply to the reason's whole. A multiplier that reads ×1.0 is grey. A row breaks between its parts (before a galaxy region, before a count) and never inside a span of years, and a favourite's title sits in quotes. On a phone a tap on the dot opens the tooltip and stays on the page. Clicking a tile anywhere else opens the anime page (7.6 for the way back).

## 3b. See-all Pages

The see-all pages list past a cap as a grid of the 3a tiles, 60 at a time behind **Show More**. Returning from a tile re-expands the list far enough to show it, as the search does (4.3). The count reads "N anime" (or "media"), with a "+" when more match than the list shows; a list of 1000, the most a search returns, always reads "+".

**A row's see-all** (`/browse/<key>`) lists the row's search up to the row's own limit:
- "Back to browse" ("Back to home" for a home row, "Back to discover" for a Discover one) returns to the row, centred, its header flashing briefly.
- The title, with the row's season pill. **Open in search →**, on the back link's line at its right end (as the media page's To anime), opens `/search` with the list's search as currently refined.
- Toggles grouped as the filter sheet (4.4) groups them, each with "Any" first: its Top and Watchlist choices, plus `Watched: Any | Not yet | Already` ("Already": at least one entry rated). A row offers only what fits it (Announced continuations, built from your ratings, has no Watched). A choice a row makes by default is lit from the start (Fresh: Top 75%); tapping the lit choice clears it. On a phone each group's label sits above its toggle, which spans the width; from 640px the groups spread to both edges of each line.
- Some rows offer the **sort** menu of 4.3 (New this season, for one); the others name their order instead ("Latest aired · Newest first").
- A row showing Top 75% for a thin Top 50% (3a) opens on 75%, lit from the start; picking 50% sticks.
- **Reset**, shown while the list differs from its defaults (a toggle or the sort changed), returns it to them — the widened 75% included.
- Toggles and sort are kept per row across opening a tile and coming back, and reset on leaving Browse for any other page.
- A **guest** sees the toggles over ratings or the watchlist dimmed, with a tooltip; a row built from them shows the guest card of 3a instead of a list.

**A search's see-all** (`/search/all?q=<token>`, or `/search/all` for the default search) lists the same search up to 1000:
- "Back to search" returns to `/search`. The title is "All results for “…”", or "All results" without a query.
- A card names the mode (only with a query) and shows the search's filters as chips that can't be changed here; with neither, it is left out.
- The sort menu of 4.3; a change stays on this page. Tiles follow the search's view: a media tile hides its cover past your spoiler frontier as 5.1 does.
- Opened from the search's **See all results**, its first 60 show at once from the results the search already has while the rest loads: the count reads "60+" meanwhile, and a **Show More** clicked before the rest arrives reads "Loading…" and opens when it does.

## 3c. Discover

The Discover tab shows one **mood** a day: a themed group of rows (Beasts & Legends, Cozy Corner, Twists & Turns …).
- Before today's spin: "Spin for today's mood" over a wheel with a segment per mood. **Spin the wheel** (or a click on the wheel) spins it for about five seconds; it overshoots a touch, settles on the drawn mood and dims the rest.
- Then a full-screen reveal of about three seconds: letterbox bars, a signature of the mood's own — a punching one lands with a freeze, a black-and-white impact frame and a shake, a gentle one flows straight through on a soft wash of its colour — a flash under which the tab turns to the mood, and its name as a title card. A tap or any key skips it.
- One spin a day: after it, the tab opens straight on today's mood — on a reload, from another device, after leaving Browse. Each mood comes round once before any repeats.
- The mood: a banner in its colour with its icon, drifting particles (After Dark's bats fly across, wings beating), and "Today's mood. Spin the wheel again tomorrow.", then its rows (3a) — starting on what you haven't watched. Inside the tab everything drawn in your theme's accent takes the mood's colour instead; the navbar and the tab bar keep your theme.
- A **guest** can't spin: the wheel and the reveal play once per visit to Browse and land on the day's mood.
- With reduced motion the wheel doesn't turn, no reveal plays and no particles show.

## 3d. Galaxy

The Galaxy tab is a map of every anime: each a star, near the ones it is most like, grouped into named **sectors** that split into **regions**. A sector with a single region is shown as the sector throughout: its name at every zoom, no region line in a star's hover or panel, and no region list in its own panel.
- Sector names show zoomed out; past about half zoom, region names replace them. Each name sits on its group's densest cluster, and names that would collide move apart as little as they can, so every group keeps its name. On a phone, or a landscape phone's shorter map, the smaller group's name hides instead and a zoom brings it back; the hovered or picked name always shows. The names button under the zoom buttons hides them all, so a star beneath one takes the hover. A name near the edge stays inside the map, a long one on two lines. Hovering a name makes it glow and greys out everything outside its sector or region.
- The wheel, a pinch, or the **+ / − / whole map** buttons zoom; the map keeps its shape at every zoom and against every edge. With a star picked, + and − zoom around it. Zoomed in, an overview in the bottom corner shows where the view is (a click on it moves there) and the hovered or picked group's stars, or the picked anime, in cyan. Deep in, stars turn into covers, growing with the zoom and never overlapping. At the deepest zoom, a further wheel or pinch leaves the view where it is.
- **Colour by:** *Sectors* (neighbouring sectors never share a colour; faded stars sit between regions, hollow ones joined after the map was fitted), *My progress* (grey not rated, your theme colour in progress / on hold / dropped, gold main story done, obsidian all done, each with its count; the glow behind the stars follows the tiers, all done glowing silver; names of areas you have rated nothing in are dimmed), or a ranking from the **Rank by** pill, which reads "Rank by" until one is picked and keeps one width whichever is: *Top rated*, *Popularity*, *Newest added*, *Latest aired*, *Your rating* or *For you*, each worded as Search's sort menu words it (4.3). A ranking colours each anime by its Top N% in it, dark to bright from Top 100% to Top 1%, anime tied in it sharing a colour; the legend names both ends ("Fewest votes ━━ Most votes"), and an anime the ranking has no value for is grey (unscored, no air date, not rated, not recommended). For you ranks only what it recommends. While a ranking loads, a line above the legend says so. Under a ranking by your own data the stars it holds stand out, and names are dimmed as in My progress.
- **Filters** opens Search's filter sheet (4.4) in its anime view, and the button shows how many are on. Show results lights the anime they keep. The rest turn small and grey and take no hover. The lit ones grow, keep the colouring (teal where they have no value in it), and are the only ones that glow and turn into covers, beside the picked star and its neighbours. A line above the legend gives the count, and My progress counts only those anime. If the filters can't be applied, it says so and the map stays unlit. The colouring, the filters and the names button survive a reload and an anime page, and reset on leaving Browse.
- Hovering a star shows its title, sector › region, score · Top N% · year, genres, its Top N% under any ranking but Top rated and Your rating, whose rank the score line and your rated line already show, and your rated state, score and Top N% among your ratings.
- **Find an anime** searches titles as Search's title mode does and suggests up to 8 anime on the map, each with its cover and year; arrow keys move through them, Enter picks, Esc closes. With nothing typed, it suggests six anime for the day under captions: *Your favourites* (two from your top 10% by your own score, or your best two while fewer sit there), *On your watchlist* (two, highest priority first) and *From the top 5%* (anime you have neither rated nor listed). A guest gets six from the top 5%.
- **Picking a star** (on the map, from Find, or from any anime the panel lists) glides the map to it, close enough for covers, and opens the panel beside the map (below it on a phone): the cover and title (both open the anime page, 7.6 for the way back), score · Top N% · year, genres (each opens its description, by hover or tap), sector and region (each a link that picks it), and its 8 **nearest neighbours** linked to it on the map. Each neighbour shows its cover and up to five things the two share, rarest first: a synopsis similarity rank ("Top 1% synopsis similarity"), genres, "Source: …", "Studio: …", "Mostly movies" (or whichever format the two share). Hovering one brightens its link and fades the others. The panel's covers carry the rated-coverage marking of 5.3 (Find's list does not).
- **Picking a name** (a click, a sector or region link in the panel, or a sector from the list the panel shows while nothing is picked, biggest first) opens that sector or region in the panel, and keeps its name glowing and everything outside it greyed until something else is picked. The map frames all its stars clear of the overview and the zoom buttons. The panel shows its anime count and how many you rated, its average score (★ MAL · You), its top genres with their share, a sector's regions or a region's sector (as links), and its five best anime by Top N%. A greyed star can still be clicked, unless the filters greyed it.
- Clicking a neighbour picks it; the back arrow, naming what you came from, walks the picks back. **✕** closes the panel, forgets the picks and glides back out to the whole map.
- A **guest** sees My progress dimmed, with a tooltip, the rankings by your own data disabled in the Rank by menu, each saying why, and no rated counts in a group's panel; the rest is the same.
- An **admin** gets a card under the map: when the map was fitted, and **Rebuild map**, which asks for the admin's username (as a backup restore does), then queues the rebuild (the bell tracks it); the new map shows on the next visit.
- Until the first map is fitted, the tab says so instead.

---

## 4. Search Flow

### 4.1 Anime/Media View Toggle
- A small pill-shaped toggle sits in the top-right corner of the search page, below the navbar — the same pill as the ratings and watchlist grain toggles
- Default view: **Anime** (aggregated search grouping media by parent anime)
- Switching toggle: **partial clear** — carries the query, its mode, the sort and every filter into a fresh search token except what doesn't translate: relation type (media only), the airing scope (anime only), the view-relative ranges (episodes, scored-by, duration, watch time; the 0–10 scores, MAL's and yours, carry) and the rated states only one view has (4.4). Then it re-runs the search; the sheet's options follow the new view
- The `view_type` is encoded in the search token, so "Back to search" restores the correct toggle state
- SearchBar placeholder changes: "Search anime..." / "Search media..."

### 4.2 Submitting a Search
1. User types a query in the search box (filter button on the left, showing how many filter groups are applied; search button on the right)
2. Optionally picks a mode with the pills under the box: **Title** (default), **Description** or **My notes** (shown to a guest but disabled, with "Guest accounts have no notes to search"). With text in the box a mode click re-runs the search; with nothing typed it only changes the placeholder (Description's "Describe a story, a character, a theme..." shortens to "Describe a story..." on a phone)
3. Optionally opens the filter sheet (left icon) and applies filters (4.4)
4. Submits via the Enter key or the search button on the right of the input; the filters already applied stay
5. Frontend POSTs filter params (including `view_type`) to `/filters/create-token` → receives a search token
6. Navigates to `/search?q=<token>`

### 4.3 Search Results Page
1. Page reads `q` param from URL
2. `GET /filters/verify-token?token=…` → receives decoded filter params (including `view_type`)
3. View toggle is set to match the decoded `view_type`
4. The query box, the mode and the filter chips show the decoded search. A **guest** opening a shared link that reads the caller's own ratings, notes, watchlist or recommendations gets the search without those parts (a notes search becomes a title search) and a yellow notice saying so
5. `GET /search/anime?...` or `GET /search/media?...` fetches results based on view type
6. Results display as cards in a grid
7. "Show More" button loads 20 more results per click; when more than 50 match, **See all results** beside it opens the search's see-all (3b)
8. If no results: "No results found :-("

**Results header:** above the cards, the result count ("50+ anime" when more than 50 match), a **sort** menu and a direction arrow. The menu opens with its right edge under the arrow, and each sort option says under its name what it orders by. Best match appears only with a query — without one the list is Top rated; Random is daily, the same shuffle for everyone today; Your rating is disabled for a guest. **For you** orders by your recommendations, best first, and is disabled for a guest too. The arrow reverses the order, its tooltip naming the current direction; where reversing means nothing (the query's own order, a daily shuffle, your recommendations) it is inert, its tooltip saying the sort has no direction. A sort applies at once and lives in the link, so a reload or "Back to search" keeps it. Submitting a **different query** starts again from Best match and keeps the filters; switching mode keeps the sort.

**Returning from a card** (7.6) shows the results at once, here and on the see-all (3b): the last search each loaded is kept for the trip, reloaded only if its results could have changed meanwhile. It re-expands the list far enough to render the one you opened before scrolling to it, so a result deep in the list doesn't need its "Show More" clicks repeated. Expanding issues no request — the results are already in hand. An expansion wider than that card needs is left alone.

**No token** (`/search` with no `q`): the page runs an **empty search** (no query, no filters) in the user's default view, so it lands on a browsable, ranked list (the backend orders an empty query by weighted score) instead of a blank page. Typing a query or applying filters then navigates to a normal `?q=<token>` search; a search asking for nothing past this one, Top rated picked by hand included, stays on the bare `/search`.
9. If no search performed yet: "Start searching!!!"

**No-query ranking:** With no query (browsing, or filters only — e.g. arriving from a studio link), results are ordered by the vote-weighted MAL score each card shows, highest first, with unscored anime last. Filters choose which anime appear and never change a card's score or where it sits relative to the others, so a filtered list reads in the same order as the unfiltered one.

**Title-query matching:** A title query **filters**: the results are the anime (or media) whose title — in any language, including synonyms and, in the anime view, the titles of any of its entries — contains the query or nearly does. Literal matches come first, then near-misses that tolerate a typo (`frieran` → Frieren); a looser match (`friren`) shows only when nothing matches better, and a query no title matches even loosely yields "No results found". Describing a show in title mode therefore finds nothing — Description mode is the way to search by plot. Search ignores **capitalization** and surrounding spaces (`Kurokos` and ` kurokos ` find the same).

**Description-query matching:** A description query (Description mode) shows first the entries whose synopsis or title contains every word of the query — as the start of a word, so `rintaro` finds Rintarou but `izumi` does not find Nishizumi — then entries close in meaning. Less related entries are left out, so a short list, or "No results found", is normal. When nothing matches, the query is retried once tolerating a typo at the end of a word (`izumy` → Izumi).

**Notes-query matching:** My notes searches your own rating notes the same way: notes holding every query word first, then notes close in meaning, judged against your notes as a whole. An anime matches through any of its entries' notes, and each card quotes the note (5.1, 5.2).

### 4.4 Search Filters
Filters live in a **sheet** that slides in from the right (full width on a phone), opened by the filter button or a chip. Edits are **staged**: **Show results** applies them as a new search; closing the sheet (✕, Esc, a click outside) discards them; the sheet's own **Clear all** resets only the sheet's filters, keeping the sort. Clearing — Clear all, or a tag's ✕ — leaves the sheet scrolled where it was. Options adapt to the current view type.

- **Yours** — **Rated**: any of the rated states (anime: Unrated, In Progress, On Hold, Dropped, Main Done, All Done; media: Unrated, Completed, On Hold, Dropped — the watch statuses read as on the rating badge). **Your score** (0–10, stepping by your rating step; the anime view reads your mean over its rated media, as the Your rating sort shows, the media view your rating) and **Your top** N% (Top's choices under Score, ranked among your own scores as the Top N% badge ranks); unrated rows never pass. **Watchlist**: Any / In list / Not in list. **Recommended only** ⓘ keeps the anime your ranking recommends, the Home row's see-all; its chip reads "Recommended", or "Not recommended" for a link asking for the rest. A guest sees "Guest accounts have no ratings or watchlist to filter by." instead
- **Release** — Airing status, with a **Main / All** toggle and an ⓘ listing what each status keeps in the anime view (its chip adds "main story" under Main), Season (a year alone, "2027 (season unknown)", finds only what MAL names no season for), **With sequels** ⓘ: Any / Only / None — anime with more than one main-story entry (seasons, movies, remakes), or with one; in the media view, their entries. Its chip reads "With sequels: Only" or "With sequels: None"
- **Score** — Score (0–10), **Top** N% (Any · 5 · 10 · 20 · 50 · 75 — keeps what the detail page's "Top N%" badge shows at that cut-off or better; a link carrying another value adds it to the list), Scored by (logarithmic — the average over main entries in the anime view)
- **Content** — Genres (below), Studios with an **Any/All** toggle (default Any), Source, Media type, Relation type (**media view only** — a per-media property, meaningless on aggregated anime rows), Age rating. Searchable tag-selects, max 5 each; the list stays open after a pick
- **Length** — Episodes (logarithmic — the aggregated sum in the anime view), Duration per episode (media view only), Total watch time (logarithmic)

**Genres** (the anime view lists only majority-qualifying genres) start as one group: an **Any/All** toggle (default All) over the genres picked, and a **Without** row with its own Any/All — Any drops an anime carrying any of them, All only one carrying every one ("without Drama & Comedy together"). A group's Without offers only genres not picked in it, and the reverse. **+ Add a group** turns the field into numbered cards, each with its own toggles and ✕, joined by **Any group / All groups** (default Any group; the divider reads OR or AND); three at most. A **Reads:** line spells the expression out, its AND / OR / without / together in the theme colour, breaking between groups first and then between genres. What is picked runs as picked — nothing is removed, the sheet warns instead, in a yellow notice: when the groups can never match (a genre both required and excluded), when they match every anime, and when a group changes nothing, whose card then reads "Group N · changes nothing". A group with nothing picked reads "Empty — ignored" and is dropped on Show results.

**Everything chosen = no filter:** choosing every rated state, or every option of a list every media has a value in (airing status, say), filters nothing and shows no chip. A list some media leave blank, Studios or Season for instance, still filters with every option chosen: no option offers blank, so those media drop out. Genres run as built.

**Range sliders:** dragging a thumb back to its end clears that side of the filter, and the readout shows the catalogue's bound again. A value set by a link keeps its exact number until its thumb is moved.

**Applied-filter chips** sit under the search box, one per filter group, the group's name in bold ("Genres: Action & Comedy", "Rated: Dropped", "Top 20%", "Scored by ≤ 2,965,820"). ✕ removes that group and re-runs the search at once; clicking the label opens the sheet. A chip breaks between its values rather than inside one, the next line starting on the "or" or "&". The genre chip reads as the Reads line does and breaks between its groups first; a ⚠ beside its label repeats a sheet warning on a tap. A chip that wraps is only as wide as its longest line. With two or more chips, **Clear all**, on its own line under them, removes every filter and nothing else.

**Behavior:**
- Filter options come from `GET /filters/options?view_type=anime|media`, cached per view for the session; a finished scrape (which can widen a slider or add a season/studio) drops the cache
- Applying filters creates a new search token and navigates
- **Anime view:** filters apply to the value shown on the anime card, not to individual media. Age rating uses the max across media; airing status matches what the card shows, its upcoming content included, so one anime can match two (the ⓘ lists what each keeps); under Main, over the main story alone. Source matches any of the anime's media — the same list its detail page shows.

---

## 5. Search Result Cards

**On a phone** (below 640px) the card narrows: a smaller cover; the season, the airing status and the age rating (with "✓ Complete" behind it) on a line each; the score with its count stacked above the watch time. The anime view leaves out the relation and media-type counts (the anime page has them); the media view moves its relation and media-type badges under the cover. The genres become one line under the cover — as many whole names as fit, then "+N". **From 640px** the season, age rating and "(status)" share a line, every badge sits beside the cover, and the watch time and score span the card's foot — the watch time under the cover, the score at the right — level with the card beside it where results run two columns (from 1024px). The score's star and the watch time's clock are in your theme colour.

### 5.1 Media Card (media view)
Each media search result card shows:
- Cover image (lazy-loaded, with fallback; blurred until revealed when spoiler-protected, 10.2)
- Title, score + scored-by count ("1.2M ratings"), anime season (on every page the year alone, "2027", while MAL names no season), airing status, age rating
- Genre tags, media type tag, relation type tag
- Total watch time
- A colored bookmark icon when the media is on your watchlist (tinted to its list's color). Its tooltip says the list, the priority and the day it was added ("Plan to watch · High priority", "Added Mar 4, 2026"); on a phone a tap opens it and stays on the page
- A **rated band** in the theme colour around the card edge when you have rated this media. A media is rated or it isn't, so it never shows the gold or obsidian of 5.3
- In My notes mode, your note on it, quoted on one line (full text on hover)
- Clicking navigates to `/media?uuid=<uuid>` (back navigation: 7.6)

### 5.2 Anime Card (anime view)
Each anime search result card shows:
- Cover image (from anime, lazy-loaded with fallback)
- Title, with a small emerald "✓ Complete" badge when an admin has marked the anime story-complete (no tooltip in search — the full explanation lives on the detail page)
- Average score + average scored-by ("1.2M ratings/media"), season range (e.g., "Spring 2017 - Winter 2024", wrapping only after the dash; a year alone is left out when another entry gives a season of it)
- Airing status for active/upcoming anime ("Currently Airing + upcoming content", "Not yet aired", or "upcoming content" for finished anime with announced sequels)
- Age rating (max across media)
- Genre tags (strict majority rule: genre must be on >50% of media), the one on most of its media first
- Relation type badges with counts (e.g., "Main Story: 5", "Side Story: 2")
- Media type badges with counts (e.g., "TV: 3", "Movie: 1")
- Total watch time (summed across media)
- A colored bookmark icon when any of the anime's media is on your watchlist — solid for one list, a gradient when it spans several. Its tooltip gives a line per list, with its best priority and, when several media are listed, how many are on it ("Plan to watch · High priority (3)"), each led by a dot in its colour when there are several lists; then when they were added: "Added Mar 4, 2026", or the earliest day as "First added Jan 12, 2026" when they were added on different days of yours. A phone taps it as in 5.1
- A **rated band** around the card edge showing how much of the anime you have rated — see 5.3
- In My notes mode, the note of yours that matched best, quoted on one line (full text on hover)
- Clicking navigates to `/anime?uuid=<uuid>` (back navigation: 7.6)

### 5.3 Rated-coverage marking

Both card types carry how much of the title you have rated, drawn on the **card**
— cover art varies too much for a mark on it to stay legible, and anything
overlaying an image reads as part of it. The galaxy panel's small covers (3d) are the
exception: with no card around them, the ring and a narrower band sit on the cover itself. Three tiers: the **theme colour** for
partly rated, **gold** for the main story done, **obsidian** for everything done.
Which tier a title earns is in [ratings.md](../../docs/features/ratings.md).

A band inside the card edge fades toward the middle, over a crisp outer ring.
Gold and obsidian are fixed colours, not theme tokens, so they mean the same
thing under every theme. Guests and restricted users see no marking — neither
can rate.

---

## 6. Anime Detail Page

### 6.1 Loading
- Page reads `uuid` param from URL
- Fetches anime detail (`GET /media/anime?anime_uuid=`) and, for a user who isn't a guest, their ratings for its media (`GET /ratings/anime?anime_uuid=`) in parallel; a failed ratings read fails the page
- For a signed-in user who isn't a guest, also fetches the anime's place in their ranking (`GET /media/anime/recommendation?anime_uuid=`), and again after a rating or a watchlist change made on the page
- While loading: centered "Loading..." pulse animation
- On error: centered red error message

### 6.2 Hero Card
- Same blurred cover background pattern as media detail
- Title (English preferred), alternate titles, airing status badge: green (Currently Airing), yellow (Not yet aired), blue (upcoming content), grey (Finished Airing)
- The green badge names an end date when MAL has published one ("Currently Airing until Sep 19", or "until 2027" when MAL gives only the year): a main-story finale still ahead, else the latest still ahead, a date before its own year alone; a passed one only when every airing entry has an end, at month precision on a 1st. A year alone has passed once it is over. Finished and not-yet-aired titles never show one
- When an airing entry has no end, or several air at once, the badge's text is dotted-underlined and its tooltip (a tap on a phone) lists each airing entry under its title: MAL's end ("Ends Dec 25", "Ended Dec 21", "Ends in 2027"), else for a TV show of up to 13 episodes an estimate of a week per episode from the premiere ("Estimated to end around Jan 10", with a note saying so), else why there is none
- With announced sequels the qualifier follows the date ("Currently Airing until Sep 19 + upcoming content"), and moves to a second line whole — never mid-phrase — only when the badge runs out of width
- "Story Complete" badge (emerald, additive — shown alongside the airing badge when an admin marked the anime story-complete). Hovering shows a tooltip explaining it differs from "Finished Airing" (broadcast ended) — the *story* has concluded
- Average MAL score with "ratings/media" label, computed over the anime's main entries only (Main + AlternativeVersion; side stories and recaps excluded); hovering the score pill shows a tooltip clarifying it's the MyAnimeList community score across the main entries, not Phsar users' ratings. The pill's star is in your theme colour; on a narrow screen the row wraps, the pill and the count each staying whole
- A small "Top N%" chip after the rating-count text (always visible, color-ramped) showing where this anime ranks among all scored anime by its vote-weighted MAL score (main entries only); hovering explains the top-N% standing and the vote weighting. Hidden when the anime has no scored main entries
- Relation type badges with counts (e.g., "main: 5"), media type badges with counts (e.g., "TV: 3")
- Age rating badge (max across media), genre badges (strict majority rule, most frequent first) — hovering a genre badge shows its description when one is seeded
- Stats grid: total episodes, media count, season range, total watch time — two columns, four from 1024px
- Source names — every source its media have, most frequent first — each a button linking to an anime-view search filtered to that source
- Studio names — most frequent first — each a button linking to an anime-view search filtered to that studio ("other anime from this studio"). The Source and Studio rows' badges line up
- **Watchlist bookmark** (inert, not hidden, for restricted users, its tooltip saying why): outline when none of the anime's media are listed, filled/gradient (colored by the lists in play) when some are; then its tooltip says what the anime search card's does (5.2), then "Click to edit". Clicking it when empty opens a bulk-add dialog (adds all **main** media — Main + AlternativeVersion — with an optional "Include side stories" checkbox that offers side stories only, not summaries/recaps). Clicking it when populated opens the same dialog in **update** mode over exactly the media already listed — prefilled with their list, priority and note, so a whole anime moves between lists or priorities in one step. Removal lives inside that dialog as a click-to-arm button (first click relabels to "Sure?", with "Click again to confirm" as its tip, a second within ~3s clears all of this anime's watchlisted media; a double-click only arms it). When the listed media don't share one list or priority, the dialog says how many of each they span and preselects neither, so saving can't silently demote one of them. The dialog appears once the stored values have loaded, so it opens already in add or update mode. If loading them fails, the dialog says so and Save stays disabled until it is reopened
- **Recommendation dot**, between share and bookmark: the dot of the For you tiles (3a, "Tiles"), its tooltip opening below. An anime the ranking leaves out gets a hollow dashed ring instead, never the grey of a ranked one, its tooltip headed "Not ranked" over why: not on the galaxy map yet, nothing of its main story aired yet, nothing to start until more of it airs, its story finished (a rewatch is ranked once it's on a watchlist), or dropped. A guest sees no dot
- **Share** icon, left of the recommendation dot: opens the share dialog (see 6.7). **Never disabled** — when you've rated any of this anime's media it offers your rating card, and when you haven't (including on a guest account, which can't rate at all) it offers the info card instead, since telling someone about a show you haven't watched is the case that card exists for
- Below 768px, while the cover sits above the details, the icon actions form a centered row under the cover, so the title keeps the full width

### 6.3 Synopsis
- Same collapsible description card as media detail (from anime description)

### 6.4 Media Table
- Compact table with rows for each media in the anime
- Each row: small cover thumbnail (40x56px, blurred when spoiler-protected), title (two lines at most; preceded by a small colored bookmark when the media is on your watchlist) + relation/media type badges, season, score, airing status dot
- Clicking a row navigates to `/media?uuid=<uuid>` (origin params preserved — see 7.6)
- **Select mode**: "Select" button in table header toggles select mode
  - Checkboxes appear on left of each row
  - Clicking rows toggles selection instead of navigating
  - Action bar slides in: "Select all/Deselect all", selected count, then the actions — "Rate", "Watchlist" — left-aligned after the count and wrapping as needed; on a phone they take a line of their own
  - "Remove from Watchlist" button appears when any selected media are on your watchlist
  - "Delete Ratings" button appears when any selected media have existing ratings
  - **Rate** opens BulkRateDialog: score circle + slider, note (applied to the chronologically-last main media — the order the media table shows, not click order), collapsible attributes grid (as on the media page, 7.4), and the same "How you rated similar titles" panel as the media page (bulk is anime-scoped, so neighbors come from other anime). Not-yet-aired media in the selection are excluded from the rating with a yellow warning (they stay selected, since the selection also feeds the future watchlist); if every selected media is not-yet-aired, Save is disabled. Overwrite warning shown if any selected media already rated. On save: exits select mode, shows "Note Added" info dialog naming which media received the note.
  - **Delete Ratings** opens a destructive confirmation dialog saying the ratings go with their watch history, how many of the selected were watched more than once, and that it can't be undone. Submits `POST /ratings/bulk-delete`
  - **Watchlist** opens BulkWatchlistDialog: pick a list + priority + note (list + priority apply to every selected media; the note goes on the chronologically-first main media only — the mirror of bulk rating's last-main note, and every other media keeps its own note). Selected media that are already listed prefill the form, so re-saving to a different list keeps their priority instead of resetting it. The note box shows the note of the media the note will land on within the selection. A selection mixing listed and unlisted media can be saved unchanged — that lists the rest. On save it exits select mode; the row bookmarks reflect the change
  - **Remove from Watchlist** opens a guarded confirm dialog and removes exactly the selected media that were on the watchlist (the bulk-delete silently skips the rest)
  - "Cancel" exits select mode and clears selection

### 6.5 Ratings Overview ("Your Ratings")
- Appears when the user has rated at least one media in the anime
- **Stats gauge**: Average score displayed in a gauge chart (formatted to 1 decimal), a media-rated / total progress bar, and an episodes-watched stat crediting the actual episodes watched (every status). Its `/ total` denominator + bar appear only when every rated media has a known episode total; if a watched media has an unknown total (a still-airing series), the stat shows just the bare watched count to avoid a misleading ratio. On-hold count badge (amber) and dropped count badge (red)
- **Rating Timeline**: Bar chart with one bar per media in release order, colored by relation type (Main Story = theme primary, Alt Version = yellow, Side Story = accent red, Summary = secondary green). Dropped items at 50% opacity, on-hold at 70%. HTML legend showing active relation types. Tooltip shows title, media type, relation type, season, and score; dropped/on-hold entries get a "(Dropped)" / "(On Hold)" suffix.
- **Attribute Summary** (side by side from 1024px, stacked below):
  - *Quality Radar* (pentagon): 5 quality axes (animation quality, dialogue quality, character depth, story quality, ending quality) normalized to 0–1 scale with 3 split rings. Tooltip shows closest label per axis or "--" for no data. `ending_quality: not_applicable` is excluded from averaging. Where the chart is narrow (a phone) the axis names take two lines and the web shrinks to fit them. Always drawn whenever this section appears — with no quality attribute rated it shows the bare web and muted labels, so the radar and the pills are never shown one without the other.
  - *Descriptive Pills* (orbital): 6 descriptive attributes (pace, 3D animation, watched format, fan service, ending type, originality) displayed as tilted pills arranged in an elliptical orbit. Each shows "Label: Value" or "--" for no data — the auto-set `ending_type: not_applicable` reads as "--", since it records that the watch never reached an ending rather than an answer about one. Hover straightens and scales the pill. Click triggers a color-burst glow animation cycling through the chart palette.
  - *Pill values are anime-level aggregates* over the **main story** (Main + AlternativeVersion) in release order, falling back to every rated media when no main entry is rated; a side story moves no pill except Watched Format, which also reads the full watch. Ending Type reports the last main entry rated. Beyond the enums' own labels a pill can read `Slow-ish` / `Fast-ish`, `Both`, `Distinctive` / `Unconventional` / `Exploratory` (originality sitting between two of conventional, unique and experimental), and `Mixed` where the ratings genuinely split. The rules and their cutoffs live in `utils/ratingAttributes.ts`.
  - *Collapsible details*: "Show attribute details" toggle expands stacked distribution bars for all 11 attributes. Unrated attributes shown greyed out with "No data" label. A value keeps one colour wherever it appears — the red, yellow, green, purple scale your scores use (8.3), running worst to best on a quality attribute — with a thin gap between segments. `ending_quality: not_applicable` (auto-set on on-hold/dropped ratings) is treated as unrated — excluded from the bars and the radar.
- **Notes**: Collapsible list of user notes per media (first note visible, "Show all N notes" to expand)

### 6.6 Back Navigation
- The media page's back button (7.6)

### 6.7 Share Dialog (anime + media)
- Reached from the share icon on either hero (6.2, 7.2). Same dialog on both — only the data differs: the anime grain aggregates across the anime's rated media, the media grain shows that one entry
- **Two cards, picked by whether you've rated the title — never by what kind of account you have.** Rated → the **rating card**, and a "My rating / Just the anime" toggle above the preview to switch. Not rated → the **info card**, with no toggle, since there's no alternative to choose. A guest account is simply always in the second case
- Switching with the toggle **reuses an image already built** in this dialog session — the swap is instant, and closing the dialog is what discards both
- On open it builds a **1080×1350 portrait PNG** and shows the generated image itself as the preview (not a live preview), so what you send is exactly what you saw. While building: "Building your image…"
- Both cards share a frame: PHSAR wordmark, a label top-right ("My rating" / "Check this out"), cover image, title in your name-language setting, catalog facts, and the site host + today's date, on your **active theme's** gradient and accent colour
- The **rating card** adds: your score at your rating-step precision, a status line beside the score, the 5-axis quality radar and the 6 descriptive pills
- The **info card** adds: the airing-status badge (and "Story Complete" where it applies, anime only) under the title, the genre + age-rating chips in your theme colour, the source and studio chips on two aligned rows, and the synopsis where the rating card puts the radar. Each of those two rows stays one line: it shows as many chips as fit and folds the rest into a "+N", and a first name too long to fit is trimmed with an ellipsis. At most 6 genres are shown, the rest folding into a "+N" chip, and a long synopsis is trimmed — the card is a fixed size with nothing to scroll
- **No card carries a time-relative fact** — the airing badge omits the "until Sep 19" end date the detail heroes show
- The info card **never drops a fact it doesn't have**: a missing episode count reads `-- eps`, and a missing genre/source/studio/age chip is a `--` chip, so "not on record" can't be mistaken for a rendering fault in an image you're sending on
- **Titles**: the anime card shows no secondary title (an alternate-language name reads as noise on a glanceable card). The media card shows its parent anime's name underneath, unless that name is identical to the media's own — a single-season show would otherwise print the same string twice
- **Catalog facts**: media grain is one line, `type · season · total runtime`. Anime grain is the season span plus `episodes · total runtime`, on **one** line for a single season and **two** when the span is a range (`Fall 2020 - Winter 2026` plus the length facts overflows a single line). The runtime is always the catalog's full length, never the partial you've watched — this line describes the show, not your progress
- **Status line** beside the score: anime grain gives the rated-vs-total split per relation bucket (`3/5 main media · 1/2 side media · 1/1 recap`, main = Main + AlternativeVersion), and a bucket the anime has no media in is omitted rather than shown as `0/0`. Media grain gives watch status + episodes watched + rewatch count. The episode count appears on exactly one of these two lines: the status line carries it as watched-of-total, and only a rating with no recorded count pushes it back up to the catalog line
- The **info card** shows the same breakdown without the numerator (`5 main media · 2 side media`) and puts it in the catalog facts, below the watch time — there's no progress to report, only what the franchise contains. On the media grain the episode count moves up into the catalog line for the same reason
- **Not-yet-aired media never count** toward the anime grain's buckets — an announced sequel would otherwise make a fully-watched franchise read as unfinished
- **A one-entry anime uses the media wording**: a film or single-season show shows `type · season · runtime` and its own watch status, not `1/1 main media`. Measured over the aired entries, so an announced sequel doesn't change the shape
- **Attributes are always shown**, unlike the page's Attribute Summary: unrated radar axes leave the web bare with muted labels, and unrated pills read `--` in grey. A standalone image should show what wasn't rated rather than silently drop it. The auto-set `not_applicable` ending (on an on-hold/dropped watch) counts as unrated — on the card **and** on the anime page
- **Cover unavailable** (missing, or the fetch fails) → the card falls back to the "No image" placeholder; the export still succeeds
- Actions: **Save image** downloads `phsar-<slug>-rating.png` (or `phsar-<slug>.png` for an info card — the filename shouldn't promise a score the image doesn't carry), and **Share** appears only on devices whose native share sheet accepts files (mobile) and hands the PNG straight to the OS picker — WhatsApp, Signal, Telegram etc. Dismissing the native sheet is not an error
- **On iPhone/iPad the two collapse into one "Save or share" button** that opens the sheet: a download there lands in Files, and only the sheet's "Save Image" reaches Photos — so both outcomes are behind the same picker and a second button would be a duplicate
- The sheet is handed the title's **deep link** (`/anime?uuid=…` or `/media?uuid=…`) alongside the PNG, so a messenger shows both and the recipient can open the title rather than retype it. The link carries the uuid only — none of the sharer's `q` / `from` / `job`
- Whether both travel is the platform's call, asked as a single `canShare` on the exact payload. Where a platform accepts files but refuses files-plus-url, **the PNG is sent and the link is dropped**
- Following that link while signed out lands on `/login` carrying it as `?next=`, so the recipient signs in and arrives on the page (1.1). No messenger renders a preview card for it — the attached PNG is the preview
- While a share sheet is open the button reads **"Sharing…"** and is inert. A second click does nothing rather than reporting a failure — the sheet belongs to the OS and the page has no way to close it
- On failure: a red "Couldn't build the image." with a **Try again** button (the underlying cause is logged to the console)
- Closing the dialog abandons any in-flight build and releases the preview; nothing is uploaded or published at any point, and the shared link only opens for someone with an account

---

## 7. Media Detail Page

### 7.1 Loading
- Page reads `uuid` param from URL
- Fetches media detail (`GET /media?media_uuid=`) and, for a user who isn't a guest, their rating (`GET /ratings/media?media_uuid=`) in parallel
- While loading: centered "Loading..." pulse animation
- On error: centered red error message

### 7.2 Hero Card
- Blurred cover image background with card overlay
- Cover image (with fallback placeholder if missing or load fails; spoiler-guarded with blur (10.2) when media is beyond the spoiler frontier)
- Title (English preferred, falls back to default title)
- Japanese title and romaji subtitle (if different from displayed title)
- Airing status badge: green pulsing dot for "Currently Airing", yellow for "Not yet aired", muted for finished. The green badge names this entry's end when MAL has published one, as on the anime page (6.2); without one, the badge opens a tooltip as there
- MAL score and rating count, the row as on the anime page (6.2); hovering the score pill shows a tooltip clarifying it's the MyAnimeList community score, not Phsar users' ratings
- A small "Top N%" chip after the rating-count text (always visible, color-ramped) showing where this media ranks among all scored media by its vote-weighted MAL score; hovering explains the rank + vote weighting. Hidden when the media has no score
- Badges: media type (green), relation type (blue), age rating (orange)
- Genre badges — A→Z, in the themed primary color — hovering a genre badge shows its description when one is seeded
- Stats grid: episodes, duration per episode ("24m / ep"), season, total watch time — two columns, four from 1024px
- Source — a button linking to an anime-view search filtered to that source
- Studio names — A→Z — each a button linking to an anime-view search filtered to that studio, the row aligned with Source as on the anime page
- **Watchlist bookmark** (inert, not hidden, for restricted users, its tooltip saying why): outline when not listed, filled in the list's color when it is; then its tooltip says what the media search card's does (5.1), then "Click to edit". Clicking opens the add/edit/remove dialog once your stored entry has loaded (list select + priority + note; "Update" enabled only when something changed; a "Remove" button on an existing entry, which arms as the anime page's does, 6.2)
- **Share** icon, immediately left of the bookmark: opens the share dialog (see 6.7) for this entry — your rating card when you've rated it (one score, this media's attributes, the parent anime name as the subtitle), the info card when you haven't. **Never disabled**, including for an entry your spoiler setting is blurring: opening the dialog is a deliberate request to see this entry described
- Below 768px the icon actions sit under the cover, as on the anime page (6.2)

### 7.3 Synopsis
- Collapsible description card (4-line clamp by default)
- "Read more" / "Show less" toggle shown only when text actually overflows the 4-line clamp (DOM overflow detection with 2px threshold)
- Synopsis blurred until revealed (10.2) when media is spoiler-protected; "Read more" button is behind the blur
- HTML entities cleaned from description text; MAL attribution tags (`[Written by MAL Rewrite]`) and trailing `(Source: …)` / `[Source: …]` attributions stripped before display

### 7.4 Rating Card
- **No rating exists, not editing**: CTA card with star icon and "Rate This" button. If the media hasn't aired yet, the CTA is replaced with a notice ("This hasn't aired yet — you'll be able to rate it once it's out") and no rating can be created.
- **Restricted users**: Disabled "Rate This" button with "Upgrade your account" message
- **Rating exists, not editing**: Display card showing score circle, watch status (Completed = plain text, On Hold = amber badge, Dropped = red badge), episodes watched (with total if known), a "Watched N×" badge when rewatched (count > 1), filled attribute badges (ending quality hidden when "Not Applicable"), and note (if any). Edit, Rewatch (completed only), and Delete buttons. On a phone the buttons take a line under the title (without their icons below 360px) and the attribute badges run full width under the score and status; from 640px a larger score circle stands beside the status and the badges.
- **Rewatch**: opens a confirmation pop-up explaining the action (records another completed watch dated today, raises the count from N to N+1, can't be easily undone) before logging — a two-step guard since there's no easy undo. When the media is on your watchlist, that same dialog carries an auto-checked "Also remove from your '<list>' list" checkbox (one dialog, not a second popup), so a rewatch takes it off the watchlist unless you uncheck. Calls `POST /ratings/rewatch?rating_uuid=`.
- **Delete**: opens a confirmation pop-up saying the score, note, attributes and watch history go — naming the recorded watches when the media was rewatched — and that it can't be undone.
- **Editing mode** (new or existing):
  - Score: editable circle with direct text input + slider (0-10, step 0.5)
  - Watch-status selector (segmented: Completed / On Hold / Dropped; on a phone its label sits above it and it spans the width) — **"Completed" is disabled when the catalog has no episode total** (a still-airing series can't be finished); such a rating defaults to On Hold with a hint explaining why, while an already-completed existing rating stays selectable so it isn't trapped. The episodes-watched input is editable only for On Hold/Dropped (disabled, showing the full total, when Completed); it's clamped on blur to the episode total — or a 2000 cap when the total is unknown. Switching to Completed fills the count to the total, or clears it when there's no total.
  - Note textarea (max 1000 chars with counter)
  - Collapsible "Details" section with 11 attribute selectors (pace, animation quality, 3D animation, watched format, fan service, dialogue quality, character depth, ending type, ending quality, story quality, originality) — shows set/total count badge. Two columns while each fits, one on a phone. Once set, a selector's chevron gives way to a ✕ that clears it back to "Not set". The two ending fields (ending type + ending quality) can't be judged on an unfinished watch, so on On Hold or Dropped both are auto-set to "Not Applicable" and disabled; on Completed they clear. "Not Applicable" is never user-selectable in any dropdown (an auto-set-only sentinel). Ending quality's options are Unsatisfying / Neutral / Satisfying / Very Satisfying; 3D animation is None / Rare / Medium / Heavy (a frequency scale mirroring fan service)
  - Collapsible "How you rated similar titles" panel (shared by the media rating card and the bulk dialog) — on first expand fetches the user's ratings once (`GET /ratings/scores`) and shows up to 4 ratings from other anime straddling the current score — up to 2 you rated at the **same** score, plus a lower and a higher one for context (when you have only one same-score rating the freed slot goes to a second higher; with none it shows two lower + two higher), using only **completed** ratings so dropped/on-hold scores don't skew the comparison; the list re-selects live as the score slider moves (no refetch). Titles render in the user's name language; each row shows cover + title + score and expands to reveal that title's attributes (rows with attributes are expanded by default; still collapsible). Each attribute badge is color-coded against your current in-progress selection: green/red when a quality attribute (animation, story, dialogue, character depth, ending quality) is rated higher/lower than yours, blue when a categorical attribute differs, warm cream when it matches your pick, grey when you haven't set it — updating live as you change your score or your own selections. Empty/short state prompts the user to rate more titles
  - Submit/Update button (disabled when no changes detected on existing rating)
  - **Watchlist removal**: when the media is on your watchlist, a yellow "Also remove from your '<list>' list" checkbox sits above Submit. It shows on a **new** rating, checked except for On Hold (you're coming back to it), and switching status re-applies that default. On an **edit** it shows only once the status leaves On Hold (checked); Completed ↔ Dropped leaves the watchlist alone. Leaving it checked takes the media off the watchlist on save.
  - **Downgrade prompt**: saving a change from Completed to On Hold/Dropped on a rewatched media opens a "Remove your rewatches?" pop-up — the change removes them, since a show not finished can't have been rewatched, and can't be undone — with Cancel / Change to <status>. Without rewatches the change saves directly.
  - Cancel button returns to display mode
  - Error message display on save/delete failure
- **API calls**: `PUT /ratings/media?media_uuid=` to create/update, `POST /ratings/rewatch?rating_uuid=` to log a rewatch, `DELETE /ratings?rating_uuid=` to delete

### 7.5 Related Media Carousel
- Always shown — displays parent anime name as a clickable link to the anime detail page
- If sibling media exist: horizontal scrollable row of compact cards (snap scrolling), **sorted chronologically via the shared `chronological_media_key()` helper** (`(season_year, season_quarter, mal_id)`) — same key as the anime page's media table and the backend spoiler frontier, so those surfaces agree on order (the client-side spoiler walk can order same-season siblings differently)
  - Each card: cover image (with fallback; blurred when spoiler-protected, and a colored bookmark overlaid top-right when the sibling is on your watchlist, its tooltip as in 5.1), title, media type + relation type badges, season or episode count
  - Clicking a sibling card navigates to that media's detail page (origin params preserved — see 7.6)
  - **"You are here" marker**: a thin primary-colored vertical divider with a small pill label slots into the row at the position the current media occupies in the chronological chain. Backend computes the index (`current_position`) so the frontend doesn't need to compare dates client-side. Position 0 = current is the oldest entry (marker leads the row); position == siblings.length = current is the newest (marker trails the row). On load the row auto-scrolls to center the marker, so a long chain opens at the current entry instead of the far left.
  - Arrows page the row as on a Browse row (3a)
- If no siblings: "No other media in this anime" message

### 7.6 Back Navigation
- Shared `<BackLink>` component (in `lib/components/`) decides which back button to render based on URL params:
  - `?from=search[&q=<token>]`, or `?q=<token>` alone → "Back to search" (a search result → `/search?q=token`, or `/search` without a token, at that card; the token's `view_type` restores the correct anime/media toggle)
  - `?from=library` → "Back to library" (non-search origin used by the recent-additions panel)
  - `?from=job&job=<uuid>` → "Back to job" (admin job-detail page's failed-refresh / failed-probe / attached links → `/admin/jobs?uuid=`)
  - `?from=completion` → "Back to completion" (admin Completion tab's anime links → `/admin?tab=completion`)
  - `?from=curation` → "Back to curation" (Merge/Split candidate cards' anime links → `/admin?tab=curation`)
  - `?from=ratings` → "Back to ratings" (a rated card or table row in the `/ratings` list → `/ratings`)
  - `?from=ratings-stats` → "Back to statistics" (a You-vs-MAL scatter point **or** an Activity score-trend point → `/ratings?tab=stats`, landing back on the section you came from)
  - `?from=watchlist` → "Back to watchlist" (a `/watchlist` entry → its media/anime detail → `/watchlist`)
  - `?from=browse` → "Back to browse" (a Browse tile → `/browse`, scrolled to that row and the row to that tile)
  - `?from=home` → "Back to home" (a home row's tile → `/`, landing as `?from=browse` does)
  - `?from=discover` → "Back to discover" (a Discover row's tile → `/browse?tab=discover`, landing as `?from=browse` does)
  - `?from=galaxy` → "Back to the galaxy" (the Galaxy panel's title or cover → `/browse?tab=galaxy`, that anime picked and the map on it)
  - `?from=carousel&carousel=<key>` → "Back to the list" (a row's see-all tile → `/browse/<key>`, at that tile)
  - `?from=search-all[&q=<token>]` → "Back to all results" (a search's see-all tile → `/search/all?q=token`, or `/search/all` without a token, at that tile)
  - neither → no back button (direct-URL arrivals stay clean)
- These flags propagate across the entire anime↔media jump chain (anime → media tile, media → anime link, related-media carousel) via `buildDetailHref`'s options bag, so a deep dive like curation → anime → media → sibling stays linkable back to the origin
- The set above is closed. An unrecognised `from` falls through to the search token if one is present, and otherwise renders no back button — never a broken one. `lib/utils/navigation.ts` owns the union and says what adding to it touches
- **Back returns you to the item you opened, not the top of the list.** The list scrolls that card or row to centre and flashes it briefly, then strips the `?focus=` param it arrived with, so a refresh doesn't re-scroll. It survives the anime↔media chain like the flags above: search → anime → a media tile → back centres the **anime** card originally clicked. Which origins carry it is decided in `BackLink`, beside the labels above; the rest link back unchanged. When the item is not on the page the list lands at the top, and a share link never carries a `focus`
- **To anime →** sits top right on the back link's line, alone there when there is no back link, and opens the parent anime

---

## 8. Ratings Page

`/ratings` is your personal ratings hub (replaces the old `/statistics` placeholder). One `GET /ratings/scores` fetch feeds both tabs; all grouping, filtering, and statistics are computed client-side. That fetch is shared session-wide with the watchlist Statistics subtab and the rating-consistency panel, so visiting them in any order downloads it once — and any rating write (save, delete, rewatch, bulk) drops it so the next reader sees fresh scores.

### 8.1 Tab Navigation
- Two tabs via a `?tab=` query param: **Ratings** (`ratings`, default) and **Statistics** (`stats`). An unknown/missing value falls back to `ratings`.
- Page-level states cover both tabs: a loading state while the fetch is in flight, an error state with a retry button on failure, and an empty state ("You haven't rated anything yet" → link to Browse) when the user has no ratings. A guest gets a muted note per tab instead (can't rate / no rating statistics), and the page fetches nothing.
- Filter state survives a hard refresh, a browser back/forward, and a round-trip to an anime or media detail page (open a card, press back — the genre filter is still applied, and you land back on the card, per 7.6). Switching between the two tabs preserves it. Leaving `/ratings` for any *other* page (search, settings, the watchlist) resets the value filters, keeping the chosen view, grain and stats section. State is per browser tab and is discarded on logout or a user switch.

### 8.2 Ratings List Tab
- Ratings are grouped to the **anime level** (one card/row per anime; an anime's score is the mean of its rated media).
- **View toggle** (grid / table pills, without their icons below 360px):
  - **Grid** (default): cards grouped under score-band dividers (by integer score), each band labeled + score-colored with a count. An order arrow flips whether the highest or lowest band sits on top.
  - **Table**: sortable columns (title, your score, MAL, Δ, status, rated date); clicking a header toggles the sort. Every column shows at every width — on a phone the table scrolls sideways inside its card. A title's count ("(2 main)") never breaks inside: it moves to the next line whole, flush with the title.
- Each card/row links to the anime detail page; multi-media anime show a "N rated" indicator and a watch-status mix.
- Grid cards carry the **rated-coverage** marking of 5.3, but only its two metal tiers: every anime here is rated by definition, so "partly rated" would mark the whole grid and say nothing. A marked card tints its footer as well as its edge — on a grid of near-identical covers the edge alone is easy to scan past.
- **Filter bar**: genre filter with an any/all match toggle, season filter (both lists stay open after a pick), and age-rating chips; a "Clear all" button appears when any value filter is active. Filter options are the union of values present in your ratings (no extra fetch).

### 8.3 Statistics Tab
The charts replay their build-up animation every time you open the tab, not just the first. Five sections:
- **Overview** — your average (a gauge), ratings with their on-hold/dropped counts, anime and watch time ("122d 8h"), two columns on a phone and one row spread across the card from 768px, the figures level and the hold/dropped badges ending level with "Your average"; the row scales up with the page from 1536px. Below it a score-distribution histogram (fixed 0.5-wide buckets, main/side split per bucket) whose bars take the score colours — red under 4, yellow to 6, green to 8, purple from 8. Buckets are disjoint and upper-inclusive — a score on a boundary goes to the lower bucket, so tooltip ranges read `4.26–4.75` / `4.76–5.25` with no shared edge value.
- **You vs MAL** — a scatter of your score vs the MAL score, one point per rated media, point size scaled by MAL vote count. With enough varied points it adds a weighted best-fit line, R², and Spearman ρ with a plain-English read-out; otherwise a skip note. Clicking a point opens that media's detail page with a "Back to statistics" return.
- **Categories** — one configurable horizontal bar chart with a **Genres / Source / Studios / Seasons / Age** toggle, a sort select (avg rating / rated-anime count / watch time / weighted score), and an asc/desc arrow that swaps between the top and bottom buckets. Media with no source, season or age rating are left out of those breakdowns rather than grouped under an "unknown" bar; a year without a season has its own ("Unknown 2019", spelled out in the tooltip except on the narrowest phones). Axis labels behave per dimension: genre labels carry description tooltips, studio and source labels link to a **search** filtered to them and to what you haven't rated ("what else is there"), and **season + age labels jump to the Ratings tab's grid view filtered to that bucket** ("what did I rate in Fall 2025") — the jump clears the other value filters, so it shows that bucket rather than narrowing whatever was already applied. Swapping the dimension replays the bars' grow-in from zero with no residue of the previous dimension; re-sorting instead animates the bars in place so you can watch them re-rank. The label column is a fixed width (narrower on a phone, where a long name truncates); on a phone the dimension toggle spans the card.
- **Attributes** — split into quality-scale correlations (the 5 radar attributes, shown as importance |ρ|) and categorical-choice effects (per-choice averages + a sample-weighted spread), each with an explanation of what the measure means. Every chart's axis starts at the same x down the page; on a phone the quality scales go by their first word ("Animation"), the full name in the tooltip.
- **Activity** — on a phone each chart's heading sits above its toggle. A score trend in rating order (with a selectable moving-average window) and cumulative **actual** watch time over time — episodes watched × per-episode duration, counted across every status (with a 1-month / 3-month / all range toggle, default 1 month). Clicking anywhere in the score-trend plot opens the media of the rating the hover pointer is on (its detail page, with a "Back to statistics" return) — no need to hit the small point exactly. The cumulative line runs flat to today (nothing watched since your last rating), and its y-axis labels stay readable past 99 days. On a 1-month or 3-month range the line also **starts flat at the left edge** carrying your total as of the window's start, so the window shows the period you asked for rather than beginning at its first rating — and a window in which you rated nothing shows a flat plateau at your running total instead of an empty chart. The y-axis scales to the range on screen rather than starting at zero, so a month that moved your total from 112d to 115d shows the climb instead of a line pinned to the top.

---

## 9. Watchlist Page

`/watchlist` is your plan-to-watch hub (v0.15.0). It's media-level under the hood but the UI groups entries by **lists** ("list" is the user-facing term for a tag). Restricted (guest) users keep the tabs, but each shows a muted note of what an own account would offer (can't save to a watchlist / can't create lists / no watchlist statistics) instead of its content, and the page fetches nothing.

### 9.1 Tab Navigation
- Tabs via a `?tab=` query param: **Watchlists** (`watchlists`, default — your entries), **Statistics** (`stats`) and **Lists** (`tags` — list management). An unknown/missing value falls back to `watchlists`.
- The Statistics tab shows a summary card — anime, media, queued time, already rated, continuations — laid out as the ratings Overview's (8.3), plus **Top genres / Top sources / Top studios** bars, each counting distinct anime per tag; hovering a bar shows its main/side media split and queued runtime. Source and studio labels open a search filtered to them and to your watchlist.
- The Watchlists tab loads one `GET /watchlist/items` fetch (a wide per-entry projection) on mount; both grains and both views derive from it client-side. It stays mounted (scroll preserved); the Lists tab mounts on demand.
- Filter state survives a hard refresh and a round-trip to an anime or media detail page, which also returns to the entry you opened (7.6); leaving `/watchlist` for any other page resets the value filters, keeping the view + grain choice. State is per browser tab and is discarded on logout or a user switch.
- Page states: loading, an unauthenticated prompt (sign-in link), an error state with a retry, and an empty state ("Your watchlist is empty" → browse link).

### 9.2 Watchlists Tab (entries)
- **Grain toggle** (anime / media, default **anime**):
  - **Anime**: one card/row per anime, aggregating its watchlisted media — most-urgent (min) priority, the distinct list colors (solid, or a gradient when the anime spans lists), a media count, an "X main · Y side" subtitle, and a **readiness badge** (9.2.1).
  - **Media**: one card/row per entry — the media's own list color, relation-type label, and note indicator. No readiness badge: the verdict describes a franchise, not one entry.
- **View toggle** (grid / table pills, without their icons below 360px):
  - **Grid** (default): cards grouped under **priority bands** (High / Medium / Low, High always on top), each band headed by a colored dot + the priority word + a per-grain count ("N anime" / "N media"). Within a band, cards are title-sorted. Each card shows the cover (media covers are spoiler-guarded; anime covers never are), a list-color dot (its tooltip has the lines of 5.1/5.2 without the priority, which the band says), a note indicator (media grain: the note text on hover; anime grain: a count badge whose hover lists each noted media's note, one per line, in media-table (chronological) order), and a runtime badge in the cover's bottom-right (9.2.2). On a phone a tap on any of these, or on the readiness badge, opens its explanation without opening the page; a tap anywhere else on the card does.
  - **Table**: sortable columns (list-color dot, its tooltip as the grid's without the day, which a column shows, title, priority, **Time** (9.2.2), **Note**, added date — the first listing: a remove and quick re-add keeps it), every column at every width — on a phone the table scrolls sideways in its card; clicking a header toggles the sort — the Note column sorts by note count (media grain: noted first; anime grain: most-noted first) and its cell hover reveals the note text(s). Hovering a row highlights the title link. Whole-row click navigates to the detail page (preserving new-tab / inner-link clicks).
- **Priority**, **Status** (9.2.1) and **Watchtime** (9.2.2) each filter as a multi-select **union** where an empty selection = all. **Lists** does too, with an **In / Not in** toggle (default In): In shows the picked lists combined, Not in everything except them — per entry, so an anime spanning a kept and an excluded list keeps its kept entries. Flipping the toggle keeps the picks; under Not in a picked chip renders switched off (a faint tint of its colour, a glowing theme ring, a ban icon) at the same size. "Clear all" resets every group and the toggle. A deleted list is auto-pruned from the Lists selection, and a long list name truncates in its chip. An ⓘ beside the Status and Watchtime headers explains their chips, on hover or tap; Status's also names Standalone, which no chip shows.
- Cards/rows link to the media or anime detail page with `?from=watchlist` (→ "Back to watchlist").

#### 9.2.1 Readiness ("can I start this tonight?")
Every anime gets a verdict from its watchlisted media, its ratings and what the rest of its franchise is doing. The rules — and why an entry counts as watchable, blocking or neither — are in [docs/features/readiness.md](../../docs/features/readiness.md).

- **Ready** carries no badge: an unbadged card is the ordinary case, so a badge marks only what is worth a second look.
- **Hot** — airing now or returning next season, so you can't binge it whole yet.
- **Waiting** — everything listed is watched and the rest hasn't aired.
- **Standalone** — ready despite ongoing franchise content, because one listed entry is long enough to watch on its own.

The **Status** filter chips are Ready (which also admits Standalone), Hot and Waiting. Under Ready, the media grain shows only the entries you could play now (an already-rated one stays, as a rewatch); under Hot or Waiting every entry stays.

Filtering by **list**, In or Not in, judges the anime on what is on the lists shown, so the same anime can read Standalone under one and Hot under another. Selecting a **priority** or a **watchtime** band never moves a verdict.

#### 9.2.2 Watchtime ("how big a commitment is this?")
Every card and row carries the runtime of what you have listed, shown to two units (`4h`,
`4h 23m`, `1d 2h`) — as a badge on the cover in the grid, as the **Time** column in the
table. The anime grain **sums** its watchlisted media; the media grain shows that entry's
own.

- The **Watchtime** chips band it as `< 5h`, `5–10h` and `> 10h` — about a 12-episode season
  or less, one or two seasons, and a long haul. The bounds are literal, so a title of exactly 5h or
  exactly 10h answers the middle chip and neither outer one.
- **`+` means "at least"** (`8h 40m+`): some of the anime's listed media have no runtime
  yet, so the sum is a lower bound.
- **N/A** — nothing listed has a known runtime, which in practice is the open-ended shows.
  These match no chip, so they show with no selection and hide under any, and they sort
  last whichever way the Time column points.
- A watchtime **follows the Lists chips**: it re-sums to the lists shown, because splitting
  a franchise across lists means you plan to watch those groups separately.

### 9.3 Lists Tab (list/tag management)
- **Create**: a name field (≤50 chars) + a color picker (a color circle → a dialog with a hexagon color wheel + an editable hex field, so any color is reachable; the default list's reserved orange is blocked so a custom list can't impersonate it) + "Add". Duplicate names are rejected ("You already have a list named …").
- **List of lists** (default first): each row shows a color swatch, name, a "Default" badge on the default list, and a count ("N anime · M media", or "empty"). A row is never more than two lines: a long name truncates (it reads whole in the edit field), and on a phone the count sits under the name.
- **Edit** (non-default lists): inline pencil → name + color, Save/Cancel. The immutable default "Watchlist" list can't be edited or deleted.
- **Delete** (non-default): confirm dialog, its title quoting the name whole (a long one breaks anywhere). When the list has entries, an "Move its entries to the default list instead of deleting them" checkbox chooses reassign vs cascade-delete.
- **Empty**: the default list's only bulk action (it can't be deleted) — a confirm dialog clears all its entries but keeps the list. Available on any non-empty list.
- Every mutation refreshes the bookmark colors app-wide and reloads the entries list.

---

## 10. Settings Page

Tabs under the title, **General** (default) and **Recommendations**, kept in the link as `?tab=`; an unknown one opens General. General holds the cards below, the preferences and the data export among them; Recommendations holds 10.4.

### 10.1 Theme
- "Theme" card with "Design your lobby" subtitle
- Horizontal row of theme cards (snap scrolling), paged by arrows as a Browse row is (3a)
- Each card: landscape character pic (`aspect-video`) — its seasonal version during a seasonal window, as on the home banner (3) — theme label below, `w-48 sm:w-56`
- Selected theme highlighted with `border-primary ring-2`
- Clicking a card saves immediately via `PUT /users/settings` with `{ theme: key }`
- Selecting a theme changes: app background gradient, login/register background gradient, all primary-colored UI elements (buttons, rings, badges, links, charts), the LoadingScreen sakura-ring color, and the home page hero banner character pic
- Four themes: Default (purple), Crimson (red), Ocean (blue), Forest (green)
- Theme applied via CSS class on `<html>` with localStorage sync for FOUC prevention

### 10.2 Spoiler Protection
- Three-level dropdown: Off, Blur, Hide
- **Off**: No spoiler protection
- **Blur**: "Blur covers and descriptions to avoid spoilers" — media beyond the spoiler frontier are blurred with a "Reveal" overlay on covers and descriptions
- **Hide**: "Blur covers and descriptions, and hide spoiler media from search results" — same as blur, plus media search results are filtered to only show visible media
- Spoiler frontier: per anime, all media up to and including the next unwatched **anchor** entry are visible; individually rated media beyond the frontier are also visible. Anchors are `main` AND `alternative_version` — retellings extend the story, so each alt-version gates the next (rating Evangelion TV reveals Rebuild Movie 1 but not Movies 2-4)
- Anime covers and anime-level descriptions are never spoiler-protected
- An ⓘ beside the label explains what counts as a spoiler
- On detail pages, "hide" mode falls back to blur behavior (user explicitly navigated there)
- Visibility data loaded on auth and refreshed after rating changes
- **Restricted (guest) users**: the spoiler control is disabled and pinned to **Off** — guests can't rate, so a frontier would freeze at episode 1 of every anime and hide the catalogue (they're also excluded from the spoiler-visibility cache). The Rating Step and Data Export controls are likewise shown disabled rather than hidden. Enforced server-side (`PUT /users/settings` drops `spoiler_level` for restricted users)

### 10.2a Data Export
- **JSON** and **CSV** buttons download the user's ratings and watchlist as flat media-level rows (`GET /users/export`)
- A framed bar under the buttons: "Preparing your export…" while the server builds the file, then the bytes so far over a pulsing bar (a compressed export's size isn't known ahead), or a percent and "X of Y" for a small, uncompressed one. **Cancel** stops it and saves nothing; the export buttons are disabled while one runs
- A failure stays in the bar until dismissed: "Connection lost at X of Y" (or "after X", or just "Connection lost"), or the server's reason
- Leaving the page lets the download finish and save, and coming back shows its bar again

### 10.3 Account Deletion (Danger Zone)
- Red-bordered "Danger Zone" card at the bottom of the settings page
- Glass overlay covers the entire card; the "Danger Zone" title shows through the tinted glass
- Lock icon and "Click to unlock" prompt centered on the glass
- Each click adds progressive cracks (SVG) with a shake animation; counter shows remaining clicks
- After 5 clicks the glass shatters: 10 shard fragments fly outward with rotation and fade out
- Once broken, the "Delete Account" button is revealed
- **Restricted users**: button is disabled with "You don't have permission to delete your account" message
- Clicking "Delete Account" opens a confirmation dialog requiring the user's current password
- On wrong password: "Invalid password." error below the form
- On success: non-dismissible farewell dialog ("Thank you for using PHSAR...") with "Continue to login" button
- "Continue to login" clears token and settings, redirects to `/login`
- **API call**: `DELETE /users/account` with `{ password }` body

### 10.4 Recommendations (Recommendations tab)
- "Recommendations" card, "What your recommendations learn from"
- **Rating history starts** ⓘ: the rating your own watching order starts at, so the ratings you added in bulk when you joined don't read as an order; ratings before it still count for your taste. A row shows the start in use: cover, title, the day it was rated, and "detected" or "your pick"
  - **Change** opens a search over every rating, newest first, under day headings, each with its cover and **Start here**. It opens at the start in use, and what is older than it is dimmed. **Close**, or a pick, folds it away; the button keeps its width either way
  - Picking the detected rating, or **Use detected** (shown beside a pick of another), returns to the detected start. After a pick, the detected rating carries a "detected" tag in the list
  - On a phone the row's buttons take a line of their own under the cover and title
  - While the ratings load the card says so; if they fail, "Couldn't load your ratings. Reload the page to try again."
- **Recommend hot anime** ⓘ: a select, All by default: All, Airing only, Finale within 7 days, Finale within 3 days, Finale within 1 day, None, each recommending less of what the watchlist calls Hot (9.2.1) than the one above. Airing only leaves out anything with a season due next season (an unlisted remake's first season doesn't count); a finale level also anything airing whose finale (MyAnimeList's end date) is further off or unknown; None leaves out everything Hot. What a level leaves out is never in the row or Recommended only, and For you lists it after the rest. The line under the label says what the chosen level recommends
- **Guests**: "Guest accounts get no recommendations"; the history-start picker isn't shown and the select is disabled, each setting's sub-line reading "Off for guest accounts"

---

## 11. Add to Library Page

### 11.1 Layout
- Same shell and width as Settings and Admin: an "Add to Library" heading, the form card (11.2) with a line pointing at the bell, then recent additions (11.3).
- Restricted users see the page but the form is disabled (`POST /jobs/scrape` rejects them backend-side via `require_user_or_admin` regardless).

### 11.2 Submitting a Scrape Job
- The query must be at least 4 chars (`minlength` attr + button stays disabled until 4 chars typed, surrounding spaces not counted). MAL's top-3 search is too ambiguous on shorter queries.
- Submitting POSTs `{ query }` to `/jobs/scrape`. Successful enqueue returns 202 with the new job uuid; the form clears, a toast says `Added "<query>" to the queue.`, and it bumps `jobsRefresh` (in `lib/stores/jobs.ts`) so the navbar bell refetches in tens of milliseconds instead of waiting for the next 30s poll.
- 409 dedupe: re-submitting the same normalized query within `JOBS_DEDUPE_HOURS` (default 24) returns "This query is already queued" — failed jobs don't count, so a transient MAL outage doesn't lock the user out for a day.
- 409 per-user cap: more than `JOBS_PER_USER_LIMIT` (default 4) active/queued user jobs returns "You already have 4 active scrape jobs. Wait for one to finish before queueing more."
- 429 daily cap: more than `JOBS_DAILY_LIMIT` (default 50) user_scrape submissions in any trailing 24h window — counts every status, including failed jobs, so a fast-failing client can't cycle through the limit — returns "You've hit your daily limit of 50 anime additions. Please try again tomorrow." Marked permanent so the bell hides retry.
- The job's lifecycle is then surfaced by the navbar bell (see 2.1). Long-term history lives on this page's recent-additions panel rather than the bell, which is intentionally session-scoped.

### 11.3 Recent Additions Panel
- Server-rendered list from `GET /library/recent` returning the most recent anime saved across the catalog (not just this user's scrapes). Each row links to the anime detail page with `?from=library` so the destination renders a "Back to library" button (see 7.6).
- Carries `name_eng` + `name_jap` so the frontend can call `resolveTitle(...)` with the user's `name_language` setting — no second fetch.
- Each card's cover shows a watchlist bookmark overlay (top-right) when the anime is on your watchlist, colored by the list(s) in play (gradient when it spans several), its tooltip as in 5.2 — the same indicator as the media-page related-media carousel; nothing shows when it isn't watchlisted (so guests see none).
- Refreshes automatically when the catalogue changes — above all when the bell observes a NEW `succeeded` `user_scrape` (it bumps `catalogueChanged` in `lib/stores/jobs.ts`; this panel subscribes via `onBump`). No manual reload required.

---

## 12. Admin Page

### 12.1 Access
- Only accessible to users with `admin` role
- Non-admin users are redirected to `/` on mount
- NavBar dropdown shows "Admin" link only for admin users

### 12.1a Tab navigation
- Admin sections live behind a tab bar driven by the `?tab=` query param (`/admin?tab=overview`, `?tab=jobs`, `?tab=tokens`, `?tab=curation`, `?tab=completion`, `?tab=backups`). Default tab is `overview` if `?tab=` is absent or unknown — a stale bookmark to a retired tab key still lands the admin somewhere useful instead of a blank page.
- The active tab is preserved across refresh and is bookmarkable. First paint fetches every tab's data at once, so switching afterwards is instant. That one-off fetch is the whole cost of staying mounted: a tab that polls stops while it is hidden, so an admin parked on one tab makes no requests on another's behalf. `routes/admin/+page.svelte` explains the trade.

### 12.1b Overview tab (default)
- Stat cards sourced from `GET /admin/stats/overview`:
  - **Catalog**: total anime count, total media count, anime added in the last 7 days, media added in the last 7 days
  - **Job health**: per-kind succeeded/failed counts in aligned Ok / Failed / Rate columns, with a colored success-rate percentage (green at ≥90%, amber at 75–89%, red below 75%); a kind with nothing in its window reads "—" rather than 0%. A zero is dimmed and a non-zero Failed is `destructive`, so the column reads as a single vertical line broken only where something failed. The retryable-failed subset is a native hover `title` on the Failed cell — deliberately not inline, since it qualifies the count rather than adding one, and it is therefore unavailable on touch. Kinds are **grouped by the window their counts cover** under a "Last N days" subheading, shortest first. Each kind's window is sized server-side to how often that kind runs, so the grouping is also the signal for which kinds run often. Percent cell is fixed-width + `tabular-nums` so the column edge stays aligned. The `user_scrape` row counts user-initiated submissions only — seasonal-sweep children (system-attributed user_scrapes) are excluded so a Sunday burst of Music/PV-filtered shows doesn't drag the user-facing signal down. Retryable-failed counts ALSO drop system jobs (sweeps, cron backups) since the bell's retry button only fires on user-owned rows; counting cron retries would imply admin action is available when it isn't
  - **Sweep tiers**: where every row sits in the update-sweep cycle, with an **Anime / Media toggle** (default Anime). Five rows in priority cascade — Airing now (emerald) > Stabilizing (amber) > Weekly cycle (sky) > 180-day cycle (violet) > 90-day cycle (indigo). Each row has a horizontal share-of-total bar (hidden below 640px), count, percentage, and a tooltip on the tier name paraphrasing the predicate (stabilize = first 3 sweeps; 90-day long cycle; 180-day cycle for anything that premiered over a decade ago, whose MAL metadata has effectively frozen). The Stabilizing row expands into indented per-check sub-rows ("0 checks / 1 check / …", one per stabilize sweep) showing how the stabilization pipeline is distributed — for media each row is bucketed by its own check count, for anime by its least-settled member. The number of sub-rows tracks the stabilize threshold automatically. The backend exposes these as 5 mutually-exclusive **cycle-membership** buckets at each grain (`AnimeDAO.count_by_sweep_tier_priority` / `count_media_by_sweep_tier_priority` → `sweep_tiers` / `media_sweep_tiers`); the card renders the selected grain 1:1. Membership, not due-ness — a tier counts where a row *belongs* (e.g. "Weekly cycle" counts every row on the weekly cadence, whether or not last night's sweep refreshed it), so a row doesn't empty itself when a sweep refreshes its members. Sum equals the grain's catalog total (anime count / media count). Below it, the sweep's load in media whichever grain is shown: "≈ N (+ M stabilizing) media refreshed per night on average · cap C" — N the settled buckets over their cadences, the stabilizing burst beside it. It turns red when N passes the cap (`JOBS_SWEEP_MAX_PER_RUN`), and its tooltip gives the formula
  - **Recommender**: the nightly refresh's audit, in the same fetch. A drift chart over the last audited refreshes, counted rather than dated (`RECOMMENDER_TREND`), one metric at a time (Turnover / Verdicts / Overlap toggle): quiet and active users in two colours, each group's median user solid and its worst dashed, a refresh whose group had no users a gap; the tooltip gives each group's users, median and worst, and the unknown count. An overlap that only rounds to 1.00 or 0.00 carries a tilde (`~1.00`). Then the latest refresh's watch-through — the share of picks the row offered, with bars by place on the row (the bands `POSITIONS` cuts) and by heading family — and its priors check, folded: per class the prior (the constant as written in brackets where it differs), pooled picks over expected, coloured green or red once ×1.5 off the prior and bold past ×2 or ×½, the users' range and how many users count. "Latest: <date>" opens that refresh's job page. Every figure that is not self-explaining carries a tooltip. Before any audited refresh, the card says it fills in after the next one
  - **User activity (7d)**: active users (distinct user_ids touching ratings or jobs), new ratings, scrapes submitted (user-attributed only)
- Refresh: subscribes to the `catalogueChanged` bump in `lib/stores/jobs.ts`, so the panel reloads in milliseconds whenever the catalogue changes — admin sees the catalog + activity counters move without a manual refresh. No periodic polling
- All counts are aggregate. The Overview tab is leaderboard-free — per-user breakdowns are scoped to the Jobs Log tab where they're needed for debugging
- Cache: none. Admin-only, queries are sub-150ms

### 12.1c Jobs Log tab
- Paginated all-jobs table sourced from `GET /admin/jobs` (50 rows per page, newest-first by `created_at`). Backed by `ix_jobs_created_at_desc` so the default unfiltered scan + COUNT stays cheap as the jobs table grows
- **Clustering**: the default view hides rows whose `parent_job_id` is set, so the list isn't dominated by ~50 system user_scrape children that land after every Sunday's seasonal_sweep. Each season-sweep row (`seasonal_sweep` and `upcoming_sweep` — both enqueue parented children off the same dispatcher) renders an expander chevron — clicking fetches `?parent_uuid=<UUID>&limit=500` and renders the children inline below the parent, indented with a left primary-tinted border. Re-collapse hides them without re-fetching (state cached per parent). If a sweep ever exceeds the 500-row cap, the expanded view surfaces an amber "Showing X of Y children — rest are older than the 500-row cap" notice rather than silently truncating
- Filters: **Kind** dropdown (All, then one option per job kind — built from the shared kind-label map, so it can't omit a kind) and **Status** dropdown (All / queued / running / succeeded / failed). Changing either filter resets pagination to page 1 — keeping a stale offset against a narrower filter would strand the admin past the result tail. A monotonic request-id guards against a fast filter-then-page click letting an older response overwrite the newer state
- **Filter persistence**: the active filter **and which page you are on** are held in a per-tab session store, so both stay applied — the filter also shown in the dropdowns — across admin tab switches, a job's detail page, a hard refresh, and a detour to an anime or media page opened from a job's failure list. Opening a job from page 3 and coming back lands on page 3, on the row you left (7.6). Leaving the admin section for any other page (e.g. Settings) clears it, so re-entering `/admin` starts unfiltered. It is not reflected in the URL, so browser-back after leaving does not resurrect it, and it is discarded on logout or a user switch
- Columns:
  - **Created** — short datetime
  - **Kind** — neutral badge (`User scrape` / `Update sweep` / etc., via shared `formatJobKind`)
  - **Status** — color-coded badge (queued muted, running primary, succeeded emerald, failed destructive)
  - **Duration** — wall-clock seconds since `started_at` (or `started_at → finished_at`). Live-ticks every 1s while any row on the page is `running`; queued rows show `—`. The interval is gated by a `hasRunning` derived AND by tab visibility, so neither a stable page nor a hidden tab keeps the timer alive
  - **User** — `requested_by_username` (flattened server-side from the eager-loaded relationship) or `system` for cron + seasonal-sweep children
  - **Detail** — the dispatcher's `result_summary` rendered per kind, leading on a failed row too, with the row's `error_message` beneath it in small destructive text (a job stopped part-way keeps what it gathered): user_scrape → "+N anime · +M media", update_sweep v5 → "N media refreshed · X media w/ dynamic · Y media w/ static · Z umbrella · W new attached" (v2–v4 use the anime-grained "N touched · X anime w/ dynamic · …"; v1 rows fall back to the legacy "refreshed N anime · M changed · …" copy), both season sweeps → "Fall 2026 · N entries · M new · K known" (new = scrapes enqueued, known = entries not enqueued: already in the catalogue, blacklisted or repeated; the season prefix is omitted on rows predating v0.15.3, which didn't record it), backup → filename · dump size, restore → filename, galaxy_rebuild → "N sectors · M regions · X fitted + Y placed · K names kept · D names dropped · moved P%" (fitted = the settled anime the map was trained on, placed = the rest; the dropped count shows only when a hand name found no group to carry onto; the movement is omitted on a first fit, which has nothing to move from), recommender_refresh → "N rankings refreshed · M failed" (the failed count only when some failed)
- **Click-through to detail page**: rows of kind `update_sweep` with `version >= 2`, and every `recommender_refresh` row, are clickable (cursor-pointer, hover tint, keyboard-accessible via Enter) — they route to `/admin/jobs?uuid=` (see 12.1d). Other kinds and pre-v0.14.5 update_sweep rows stay non-clickable since the detail page has nothing to add beyond what the row already shows
- **Unknown-genre-tag highlight**: update_sweep v3 rows whose `result_summary.unknown_genre_tags` is non-empty get an amber tint + a left amber accent border + an inline subline under the payload summary listing the missing tag names ("⚠ New genre tags need seeding: Survival Game, Dark Fantasy"). The seeder is the deliberate source of truth for the user-facing genre taxonomy, so unknown tags don't auto-seed — they surface here for admin to add manually before the next sweep
- **Unknown-MAL-value highlight**: update_sweep v10 rows whose `result_summary.unknown_mal_values` is non-empty get the same amber treatment, with a subline of `column: code` pairs ("⚠ MAL values need an enum member: original_source: web_comic"). The code has no enum member yet, so nothing was stored for it
- **Failed-ranking highlight**: recommender_refresh rows whose `result_summary.failed_users` is non-empty get the amber treatment, with a subline naming only the distinct error types ("⚠ KeyError") — the messages are the detail page's. A failed (stopped) row shows its error line instead
- **Row tints are single-winner**, in priority order: rose (anime removed for flipping to Hentai) > violet (delete candidates raised) > amber (unknown genre tags or MAL values, or rankings that failed to refresh) > blue (media attached via probe). Each also renders its own inline subline under the payload summary, and those are additive — only the background tint picks one; `rowTintClass` argues the ranking.
- **Delete-candidate highlight**: update_sweep v8 rows whose `result_summary.counters.delete_candidates_raised` is non-zero get a violet tint + a left violet accent border + a subline ("🗑 N delete candidates awaiting review"). Nothing is deleted — the sweep found entries MAL removed upstream, or standalone entries with no MAL traction, and queued them for the Curation tab (12.7)
- Pagination footer: `"start–end of total"` range on the left, prev/next buttons + `"Page N of M"` on the right. Buttons disable at the boundaries. `total === 0` degrades to `"0 of 0"` and both buttons disabled
- **Live refresh**: while this is the visible tab the list silently re-fetches every second when any row on the page (expanded children aside) is `running` and every 30s otherwise, skipping a tick while a filter or page load is out, so a row that was running at load keeps its Duration honest and jobs started elsewhere (another user, the bell) surface without a manual refresh. Silent, so it never flashes the skeleton or blips a transient error over a good list; a load that succeeds clears the banner a failed one left. Polling stops entirely while another admin tab is showing or the page is hidden, and on return catches up only once a poll interval's worth of time has actually elapsed. Expanded season-sweep children are not live-refreshed
- First admin paint pays this tab's filtered COUNT + SELECT alongside the other tabs' fetches; switching to it afterwards is instant

### 12.1d Job detail page (`/admin/jobs?uuid=`)
- Standalone route (not a tab — a separate SvelteKit page). Reached by clicking a Jobs Log row that opens one (12.1c says which). Direct-URL access works too; admin role is enforced on mount (non-admin → `/`)
- **Header card**: kind badge, color-coded status badge, version chip (`v3`), duration (live-ticks for running jobs), created / started / finished timestamps, requested_by username, parent-job link if `parent_job_uuid` is set, "← Jobs Log" back link (12.1c). Failed jobs render the `error_message` in a destructive-tinted banner below the metadata grid — this is the actionable info, the page omits the "predates v0.14.5" notice for failed rows since their missing counters reflect a crashed run, not an old schema
- **Counters grid** (v2+ jobs only): version-aware stats from `result_summary.counters`. v5 (v0.14.8, media-level) shows media refreshed, anime touched, media skipped (media belonging to touched anime not refreshed this run — tooltip), media w/ dynamic changes, media w/ static changes, umbrella reclassed, probes succeeded, probes failed, anime w/ new attach, orphaned studios removed, failed refresh. v2–v4 show the original anime-grained set (anime refreshed + anime w/ dynamic/static rollups instead of the media-level trio). The "Failed refresh" cell renders "—" for v<4 (not a misleading 0) and tints amber when > 0. Plus inline warning lines if `merge_detect_failed` or `cache_recompute_failed` fired (the catalog work still committed; only the post-sweep merge-detection / spoiler-cache recompute failed)
- **Failed-refresh / Failed-probe cards**: when `step1_failures` (v4+) or `probe_failures` (v5+) is non-empty, a card lists each skipped anime — title (link to `/anime?uuid=<uuid>`), `error_category` chip, and the error message. Both kept their old `last_checked_at` / `AnimeFreshness`, so the next sweep retries them. On **v8 rows only**, a 404 also lands here and carries a violet "Gone from MAL — delete candidate raised" link to the Curation tab (12.7); from v9 a 404 is not a refresh failure and gets its own card below. A progress-divergence notice fires when `items_done < items_total` — v5 progress is media-grained (`items_total` = due media, `items_done` = refreshed media) — and states the size of the gap only, pointing at the cards for the causes, since a media can go unrefreshed for several reasons and only some retry. Probe failures never widen it — their media committed; they show in the Failed-probe card. v2–v4 rows keep the anime-grained wording
- **Attached via probe card** (v6+): when `probe_attached_anime` is non-empty, a blue card lists each anime whose step-2 relations probe pulled in newly-discovered media — the anime title (link to `/anime?uuid=<uuid>`) over a `+`-prefixed list of the new media, each linking to `/media?uuid=<uuid>`. Both carry a "Back to job" origin
- **Removed (Hentai) card** (v7+): when `hentai_removed` is non-empty, a rose card lists each anime deleted this sweep because MAL reclassified it as Hentai, with the media MAL ids that were blacklisted so a later scrape can't re-add them. Titles are deliberately **not** linked — the rows are gone from the catalog
- **Gone from MAL card** (v9+): when `gone_upstream` is non-empty, a violet card lists each media MAL returned 404 for — media title (link to `/media?uuid=<uuid>`, same tab, carrying a "Back to job" origin), its mal_id, and its parent anime title (link to `/anime?uuid=<uuid>`). The heading carries the count; one "Review curation" link in the header goes to the Curation tab (12.7). A row reads "already reviewed — no new candidate" when the admin had previously dismissed that mal_id, since sticky dismissal means the sweep raised nothing for it. Nothing is deleted by the sweep — the card reports a queue the admin decides on. Capped + scrollable like the failure cards
- **Anime changes section** (v2+ only) — rendered *above* Media changes, since a sweep yields a handful of anime rows against hundreds of media diffs: for each anime with any drift in its anchor-derived umbrella fields, an `AnimeUmbrellaCard` shows the anime title (link to `/anime?uuid=<uuid>`, new tab), "anchor moved" / "embedding regen" badges when applicable, a Field/Was/Now table for the changed umbrella fields (on a phone laid out as in Media changes), and a list of per-media relation reclassifications (`mal_id=NNNN: old_rt → new_rt`). The heading carries the total and the list is capped + scrollable like the failure cards above it, so a sweep with many umbrella diffs can't push Media changes off-screen
- **Media changes section** (v2+ only): filter chips (All / Dynamic-no-rating / Rating only / Static only / Has genre-studio drift) + free-text search input (substring match across `media_title`, `media_name_eng`, `media_name_jap`, `anime_title`, `anime_name_eng`, `anime_name_jap`, `media_mal_id`). Matching rows are ranked most-substantial-first by what drifted — dynamic (excluding rating), then genre, studio, static — with rating-only churn last; remaining ties fall to the media title A→Z in the admin's name language. Each match renders a `MediaChangeCard` — media title links to `/media?uuid=<uuid>` (new tab), relation-type chip, mal_id, and a Field/Was/Now table, one row per changed field (below 640px the field sits above Was and Now). Tone colors via a left border — dynamic amber (every volatile field but the rating ones), genre fuchsia, studio indigo, static sky, rating gray (score/scored_by) — and a card's rows follow the same order as the ranking, so the noisy rating rows land last. Genre / studio drift folds into the same table as a tagset row — was-cell shows old tags with removed in red, now-cell shows new tags with added in green. v2 legacy drift kinds render a "Not auto-applied — admin review needed" subline beneath the now-cell since the dispatcher only logged them; v3 drift is always applied (audit log is the rollback path). v10 rows also carry unmapped MAL codes as static-toned rows — was is the stored value, now the raw code, with an amber "Unknown MAL code — not stored until the enum has a member" note — counted under Static only and in the static rank
- **Recommender refresh**: a Users card — attempted (of every user with a ranking), refreshed, failed — with an amber "N not reached" note when the refresh stopped early; then, when any failed, a Failed rankings card listing each by user uuid, the error, and the line of app code it passed through, under a line saying what each kind of failure keeps ([recommender](../../docs/features/recommender.md#the-nightly-refresh)). Before the job has finished, a notice says the counts appear once it has. Both are gated on the summary, not the status, so a stopped refresh shows what it gathered. A refresh that audited adds a Drift card (quiet, active and unknown rows; median / worst per metric) and the Overview card's watch-through and priors check, unfolded — each gated on its own key in the summary
- **v1 fallback**: pre-v0.14.5 sweeps (job version 1) didn't capture per-media diffs. The page renders the header + a "predates v0.14.5's per-media diff capture" notice in place of the counters/diff sections. v1 rows are NOT clickable from the Jobs Log so this fallback is reached only via direct URL

### 12.2 Create Registration Token (Tokens tab)
- Form with role selector (User / Restricted User) and expiry dropdown (1 day / 7 days / 30 days)
- "Create" button POSTs to `/admin/registration-tokens`
- On success: token string shown in a highlighted banner with copy button and toast feedback
- Changing the role or expiry selector dismisses the success banner

### 12.3 Token List
- Card title shows the live count: `Registration Tokens (N)`.
- Displays all registration tokens with: truncated token (click to copy), status badge (active/used/expired), role badge, creation date, and either an expiry date (active/expired tokens) or a "Used &lt;date&gt; by &lt;username&gt;" line (used tokens — once consumed, the expiry date is no longer the useful piece of info, so it's replaced with the consumption date)
- **Sort options** (dropdown): By Status (default: active → used → expired), Newest First, Expiring Soon (active tokens first by soonest expiry), Recently Used
- **Delete**: the trash icon on unused or expired tokens arms in place, as a backup's does (12.4). Used tokens cannot be deleted. DELETE returns 204.

### 12.4 Backups (Backups tab)
- Card title shows the live count: `Backups (N)`.
- **Create backup**: POST returns 202 with `{job_uuid}` instead of running pg_dump synchronously. A toast says "Backup queued. We'll let you know when it's ready.", and the bell shows a queued row instantly (optimistic stub seeded from the returned uuid; see 2.1) and tracks the job through to completion.
- **A running backup**: while any backup job is queued or running, whatever enqueued it, a spinner sits beside the title, its tooltip naming the job's current stage (the one the bell's row shows, 2.1) or that it waits in the queue, and **Create backup** is disabled. The card reads `GET /admin/jobs?kind=backup` once when the admin page loads, then every second while a backup runs and every 30 s otherwise, only while the Backups tab is shown and the page is visible, catching up on return once that delay has passed. The card and the bell poll at the same pace, so once both have seen a backup the spinner and the bell's row move within about a second of each other. A backup started anywhere but this card (the bell's retry, another browser tab) reaches the card only at its next idle check, so the two can disagree for up to 30 s. A check that finds a backup succeeded since the last one, including one that started and ended between two checks, refetches the dump list once, and the new row appears with a green `ok` badge and a source badge (`Manual`, `Scheduled`, `Pre-restore`, or `Upload`) without a reload. A backup that matched an existing dump adds no row.
- **Upload**: file input accepts `.dump` files; `/admin/backups/upload` runs `pg_restore -f -` to validate + compute a content hash. An upload whose DB state matches an existing dump, the job log aside, returns 409 ("identical to `<filename>`"). Uploads never move the "Current" badge — uploaded bytes are external and the backend can't verify they match live DB.
- **List**: filename (its row's actions at the end of that line; on a phone, on the row's last line), timestamp, human-readable size, the Alembic revision the dump carries (short form, beside the size), a status badge, and a source badge. The status badge is **restorability, not just file integrity**: green `ok` requires both an intact file and the live schema, and a dump on an older revision shows an amber **schema outdated** badge in its place, whose tooltip names both revisions and warns that restoring it would roll the schema back under the running app. A dump that records no revision (taken before this existed) shows a grey **unknown** badge — not flagged as outdated, but not vouched for either, which is the same judgement the startup self-heal makes when it decides whether the install has a restorable backup. The controls row shows the **live** schema revision right-aligned as the reference — it comes from the server, so it stays available even right after a migration when no dump on disk matches it. The sort option is **By restorability** and orders worst-first (corrupt → schema outdated → unknown → ok), matching the badges exactly. A named dump shows its name above the filename plus an amber "Pinned" badge. The dump whose content matches the live DB gets a blue "Current" badge (git-branch icon) and a faint blue tint on the row — this is the dump the last restore left, or (when a create dedupes) the pre-existing dump it re-confirmed, or (in the normal create path) the just-created dump itself. Deleting the current dump clears the marker so the badge disappears.
  - The `is_current` row, when the live state came from a restore, shows a "Previous state saved as `<pre-restore filename>`" line. A `pre_restore` row shows "Snapshot of the state before restoring `<filename>`". Both come from sidecar metadata (the restore stamps the pre-restore snapshot's `restored_to`).
- **Rename / pin**: pencil icon opens an inline name field (Save / Cancel). A non-empty name pins the dump so auto-retention never deletes it (admin actively chose to keep it); the row then shows a "Pinned" badge. A pinned dump shows a one-click pin-off button directly in its row (no edit mode needed) that clears the name and unpins; saving a blank name in the editor does the same. `PATCH /admin/backups?filename=` with `{name}`. Pinned dumps are kept on top of the normal rolling window — they don't consume the 14-recent / Sunday / cap slots.
- **Sort options** (dropdown): Newest First (default), Oldest First, Largest First, By restorability (worst first: corrupt → schema outdated → unknown → ok). In "Newest First" only, the Current row is pinned to the top regardless of its age — so a post-restore older dump stays salient as "what's live right now". Other sorts respect their natural order.
- **Download**: arrow icon per row. The same bar as the data export's (10.2a) sits under the card header, labelled with the filename: "Waiting for the server…" until the response starts, then a percent against the dump's size. One download at a time: every row's download icon is disabled while one runs. Saved with the original filename.
- **Restore**: rotate-back icon opens a destructive-confirm dialog that requires typing the admin's username. Disabled on `corrupt` rows. Backend auto-snapshots as a `pre-restore` dump *before* entering maintenance mode, then flips the maintenance flag, closes the SQLAlchemy pool, terminates any other DB sessions, and runs `pg_restore` ([backups](../../docs/features/backups.md#restore); timeout configurable via `BACKUP_RESTORE_TIMEOUT_SECONDS`). If the restore fails or times out, the dialog shows the error, which says the database is unchanged. After pg_restore returns, the backend warms the connection pool before lifting the maintenance gate so the first post-restore request doesn't flap the liveness probe. Result banner reports the pre-restore filename, and the "Current" badge now follows the restored dump. The pre-restore snapshot's `restored_to` is stamped to the restored dump, so the restored (now-current) row shows "Previous state saved as …" and the pre-restore tied to the current state is retention-pinned (kept until a later restore supersedes it). All non-admin users in the app are bounced to `/login` for the duration; the sticky global banner conveys the maintenance state (see 1.5).
- **Delete**: the trash icon arms in place: it turns into a red ✓ ("Click again to confirm"), a second click within ~3s deletes, and otherwise it turns back. A double-click only arms it. DELETE returns 204.

### 12.5 Merge Candidates (Curation tab)
- Card title shows the live count: `Merge Candidates (N)`.
- Admin-only.
- **List**: pending merge candidates flagged by the duplicate detector (running on every save covering new × new and new × existing pairs, at app startup covering existing × existing, and on admin demand via the Re-run detection button). Each row shows:
  - A "% match" badge (similarity score)
  - A "Split follows" badge when the merge would raise a split candidate, with the coming split below
  - A `detected_by` label (`title_studio`, `title_desc`, or `relation_link`)
  - Side-by-side anime cards labelled "Anime A (kept)" / "Anime B (merged in)" with title, romanized name, year, media count, rating count, and up to two studios — the ones both anime credit first, highlighted, then the most frequent. The recommended A is whichever side has the earliest aired media (with rating count as tiebreak); rating count is shown explicitly so the admin can see the justification.
  - Anime titles link to `/anime?uuid=<uuid>` in the same tab, for context before deciding; "Back to curation" returns
  - **Reclassification preview** (when the merge would change any media's relation type): an expandable "N media will be reclassified" line lists the per-media diffs (`old_relation_type → new_relation_type`) that would land if A absorbed B. Surfaces substance-gate demotions, alt-version labels, and anchor flips so the admin sees the structural impact before clicking merge.
  - **Coming split** (with the badge): an expandable "A split will appear for N of M media" line lists what that split would move out, each media with the side it is on now, A or B. Two or more new anime are listed as groups ("New anime 1"). Badge and line follow Swap: they show only while the side marked as kept is one whose keeping raises the split.
- **Swap A/B**: per-row ghost button next to the similarity badge. Flips which side is rendered as A vs B and changes which uuid is sent as `keep_uuid` on merge. Local-only state: the picked side stays kept through every reload of the list, and leaving the page forgets it.
- **Refresh**: spinning-arrow icon in the header re-fetches the list silently — existing rows stay rendered while the request is in flight, the spinner spins, and the keyed each-block diffs the result in place. The list never collapses to "Loading…" mid-refresh, so there's no scroll jump.
- **Re-run detection**: magnifying-glass icon next to the refresh control. Re-runs the existing × existing detection backfill on demand — primarily for the post-restore workflow (restore doesn't bounce the container, so the lifespan-startup backfill never sees the restored catalog). The backfiller is idempotent: already-flagged pairs (any status) skip via `seen_pairs`, so repeat clicks return 0. Shows a "Flagged N new candidate(s)" inline note on success.
- **Merge**: re-parents B's media onto A and deletes B (cascade-removes the candidate row + any other pending pairs referencing B). A's anime embedding is regenerated, the duplicate detector re-runs against the survivor (so freshly-valid pairs from the merged-in media surface as new candidates), and the spoiler-cache is recomputed for all users. Merge button opens an inline confirm/cancel pair, whose confirm ignores the second click of a double-click; while in flight the button shows "Merging…" and the row stays visible. On success the row leaves at once, and the reload takes cascade-resolved rows out and brings re-detected pairs in. Backend rejects with 409 if A and B share any `Media.mal_id` (a should-never-happen invariant; admin investigates manually).
- **Dismiss**: marks the candidate `dismissed` (status flip; row stays in DB so the seen-pairs filter prevents re-flagging). Same inline confirm/cancel UX. On success the row leaves at once.
- **The curation cards keep each other current**: every action and every re-detect on any curation card bumps `curationRefresh` (lib/stores/jobs.ts). Every card's list reloads silently, and the bell follows (2.1). A reload clears a card's note from its last re-detect or split.
- **A row that changed meanwhile** (a scrape withdrew it, another tab decided it): the action answers 404 or 409 and the lists reload. The card says "That candidate is no longer pending." for a 404 and shows the server's message for a 409.
- The detector itself is invisible to non-admin users; nothing about it surfaces outside this card.

### 12.6 Split Candidates (Curation tab)
- Card title shows the live count: `Split Candidates (N)`.
- Stacked below Merge Candidates on the same Curation tab. Admin-only.
- **List**: pending split candidates flagged by `find_disjoint_franchises`, which finds substance-passing media inside one anime row that form their own connected sequel chain — the BNHA↔Vigilante, Toaru Index↔Railgun, Pretty Rhythm↔(PriPara/King of Prism/Pri☆chan/AiPri) shapes. Detection runs on every save (scrape-time), inside the relation-backfiller's per-anime loop (lifespan startup + admin re-trigger), AND after every merge survivor reclassify (so a merge that surfaces previously-dangling bridges gets flagged). Each row shows:
  - A `N cluster(s)` badge (count of disjoint sub-franchises detected under this anime)
  - A `detected_by` label (`scrape`, `backfill`, `merge_survivor`, `post_split_source`, `post_split_new`)
  - **Source anime card** with title, romanized name, year, media count, rating count, its most frequent studios (same shape as the Merge Candidates A/B card)
  - **Expandable cluster preview**: a chevron-button reveals the per-cluster member list (mal_id, title, media_type, current relation_type) plus the suggested anchor mal_id and bridge-edge labels (the MAL relations that absorbed this cluster into the parent — typically `spin-off`, `parent_story`, or none-if-orphan)
- **Refresh**: spinning-arrow icon — same silent-refresh pattern as Merge Candidates (keyed each-block diffs in place, no scroll jump).
- **Re-run detection**: magnifying-glass icon. Re-runs `backfill_split_candidates` across the catalog on demand. Idempotent via cluster-signature supersede: if the payload matches an already-pending row, no insert; if the payload changed (new media absorbed since detection), the old pending row is auto-dismissed and a fresh one is inserted. Shows a "Flagged N new candidate(s)" inline note on success.
- **Split**: creates one new Anime row per detected cluster, re-parents the cluster's Media rows under the new anime (Media UUIDs are stable so any existing Ratings stay attached), reclassifies both the source and each new anime, then runs merge detection over the newly-split-out rows. The source anime's umbrella may shift if the smaller media set picks a different anchor. Inline confirm/cancel pair, as 12.5's; while in flight the button shows "Splitting…" and the row stays visible. On success the row leaves at once and an inline note reports the number of new anime rows created.
- **Dismiss**: marks the candidate `dismissed` (status flip; row stays in DB so the cluster-signature supersede in the DAO doesn't re-flag the same shape on next detection). Same inline confirm/cancel UX. On success the row leaves at once.
- Reloads and a row that changed meanwhile: as 12.5's. Here a later detection can also supersede the row with a changed split (409).
- **Stale-candidate fail-loud**: if the classifier on the cluster subset picks a different anchor than the candidate's `suggested_anchor_mal_id` at execute time (e.g., MAL added a sequel between detection and execution), the backend returns 409 SplitCandidateStaleError. Admin re-runs detection to refresh the payload.

### 12.7 Delete Candidates (Curation tab)
- Card title shows the live count: `Delete Candidates (N)`. Stacked below Split Candidates on the same Curation tab. Admin-only.
- **List**: entries that should probably leave the catalog. Detectors: `sweep_404` (the nightly sweep got a 404 refreshing this media — MAL deleted the entry upstream) and `low_signal` (a standalone anime whose only media never gained MAL traction, which aired over a year ago so it has had the chance to, and which no pending merge could take into a franchise). Nothing is ever removed from the catalog automatically. Each row shows:
  - A reason badge — `Gone from MAL · <date>` or `No MAL score · N votes`
  - The media type and `mal_id`
  - The title, linking to the media page (`from: 'curation'` → "Back to curation")
  - **Franchise context**: `1 of 78 in <anime>` or `Standalone — deletes the anime too`. This is the line that decides the action: removing a dead entry from a large franchise is routine, removing the only media of an anime removes the anime with it.
  - **User impact**, in amber with a warning icon, only when non-zero: `Deleting destroys N ratings · M watchlist entries`. Ratings, watchlist rows and watch history all cascade on media deletion and nothing else would warn about it.
- **Refresh** / **Re-run detection**: same icon pair and silent-refresh behaviour as the other cards. Re-detection runs the low-signal pass only — the 404 detector observes what a live MAL refresh returns, so it belongs to the sweep.
- **Reloads** as 12.5's, so a merge above takes its row away and a dismissed merge can add one, without Refresh. A `low_signal` row that stops fitting leaves the queue without a decision, also through a scrape in the background, which shows here on the next load.
- **Keep**: dismisses the candidate (inline confirm/cancel pair, "Confirm keep", as 12.5's). The row is removed from the list and the decision sticks — it is never re-raised until deleted from the Dismissed decisions section.
- **Delete**: opens a username-gated dialog (type the admin username, mirroring backup restore) — the heaviest confirm in the app, because deletion cascades to user data and has no undo short of a backup restore. The dialog repeats the user-impact counts, and carries a **"Block it from being re-added"** checkbox (**off** by default) that records the MAL id in `media_unwanted` so no sweep, probe or scrape brings it back. The button reads "Delete + block" or "Delete" to match. A failed delete shows its error in the dialog, which closes on its own once its row has left the queue.
- A row that changed meanwhile: as 12.5's.

### 12.8 Dismissed decisions (every Curation card)
- Each card has a collapsible **"Dismissed decisions (N)"** section at the bottom (shared `DismissedDecisionsSection` component). Collapsed by default; the list is lazy-fetched (`GET /admin/{merge,split,delete}-candidates/dismissed`) the first time it's expanded, so the common pending view never pays for the history.
- Newest dismissal first. Merge rows show `A ↔ B` + detector + match %; split rows show the source anime + "would split off: <member titles>" per cluster; delete rows show the title + mal_id + detector. Each row shows when it was dismissed.
- The counter and list stay fresh: once expanded, the section reloads with the cards (12.5) — no stale `(N)`.
- **Resurface**: each row has a "Resurface" button that arms in place as the watchlist dialog's Remove does (6.2), turning red while armed. On confirm it `POST`s `<kind>-candidates/delete?uuid=` with no body, removes the row, then refreshes the card's pending list. The freed candidate returns at once if detection still flags it; a `sweep_404` one returns when a sweep next gets the 404. Only `dismissed` rows are deletable; merged rows no longer exist and deleting a split-status row wouldn't undo the split.
- The detector itself is invisible to non-admin users; nothing about it surfaces outside this card.

### 12.9 Completion tab (Story Completion)
- Admin-only manual curation (no detector): mark an anime as story-complete when its narrative has concluded — distinct from "Finished Airing".
- **Search to mark**: a debounced search box (reuses `/search/anime`, title search) with a clear-✕ button. Results list cover thumbnail + title; each row has a "Mark complete" button, or a "Marked" label if already complete. Marking (`POST /admin/finished-anime?anime_uuid=`) clears + closes the search so it reads as a committed selection.
- **Marked list**: cover thumbnail + title (links to the anime page same-tab, "Back to completion") + "marked {date} by {admin}" audit line. Sort control: Newest marked (default) / Oldest marked / Title A–Z. Each row has an unmark (✕) button (`DELETE /admin/finished-anime?anime_uuid=`), guarded by a click-to-arm confirm, as a backup's delete is (12.4), so a stray click can't silently un-mark.
- The mark surfaces on the anime detail page (emerald "Story Complete" badge + tooltip) and on anime search cards (small "✓ Complete" badge).

---

## 13. API Endpoints Used by Frontend

| Endpoint | Method | When |
|----------|--------|------|
| `/auth/login` | POST | Login form submission |
| `/filters/options?view_type=anime\|media` | GET | The filter sheet's first opening per view (cached for the session by the `filterOptions` store; cleared when the catalogue changes, as Home's rows are (3)) |
| `/filters/genres` | GET | Genre tooltips (cached once per session by the `genres` store) |
| `/filters/create-token` | POST | Search submission |
| `/filters/verify-token` | GET | Search page load |
| `/browse/{page}` | GET | `news` for Browse's News tab, `home` for the home page's rows: each with the search it runs and the page it sits on |
| `/browse/carousels/{key}` | GET | A row's see-all load: the row with its toggles switched (`on` / `off` filter-set keys) |
| `/browse/moods` | GET | The Discover tab: the wheel's moods, and today's mood with its rows once spun — always, for a guest |
| `/browse/moods/spin` | POST | **Spin the wheel**: today's mood with its rows, the day's first spin counted; never sent for a guest |
| `/browse/moods/{mood}` | GET | Dev replay only (`?reveal=<key>`, admin): any mood with its rows, counting no spin |
| `/browse/galaxy` | GET | The Galaxy tab's first visit: the live map whole — sectors, regions, every star with its hover card's fields and Top N% — the same for a guest |
| `/browse/galaxy/neighbours?anime_uuid=` | GET | Picking a star (3d): its 8 nearest neighbours, each with what it shares, rarest first |
| `/search/anime` | GET | Anime-view search after token verification (with the token's `sort`/`sort_dir`, and `limit=61`); each Browse row's search (`limit=25`); a row's see-all (one past its own limit) and a search's (`limit=1000`); the Completion tab's search-to-mark (12.9); the Galaxy's Find an anime (title search, `limit=10`) |
| `/search/anime/uuids` | GET | The Galaxy's filters (3d): every anime they keep, by uuid. The anime-view filters, with no query, sort or cap |
| `/search/anime/ranks` | GET | The Galaxy's rankings (3d) the page doesn't already hold, For you within `recommended` |
| `/search/media` | GET | Media-view search after token verification (same params); a media-view search's see-all (`limit=1000`) |
| `/media/anime?anime_uuid=` | GET | Anime detail page load |
| `/media/anime/recommendation?anime_uuid=` | GET | The anime hero's recommendation dot (6.2): on load, and again after a rating or a watchlist change on the page. Not for a guest |
| `/media?media_uuid=` | GET | Media detail page load |
| `/ratings/scores` | GET | The `/ratings` page, the watchlist Statistics subtab, and the rating-consistency panel — one shared session-cached fetch (`ratingScores` store), invalidated by any rating write |
| `/ratings/coverage` | GET | `/search` (anime view), `/ratings` and `/browse` on mount, when stale — per-anime rated state, the caller's score for it and that score's rank among theirs: the card marking (5.3) reads the tier, and every personal figure the Galaxy shows (3d) reads them |
| `/ratings/media?media_uuid=` | GET | Media detail page load (the user's rating, `null` when unrated). Not for a guest |
| `/ratings/anime?anime_uuid=` | GET | Anime detail page load (the user's ratings for all media). Not for a guest |
| `/ratings/media?media_uuid=` | PUT | Create or update a rating |
| `/ratings/rewatch?rating_uuid=` | POST | Log a rewatch (increments watch count) |
| `/ratings/bulk` | PUT | Bulk rate selected media from anime detail |
| `/ratings/bulk-delete` | POST | Bulk delete ratings from anime detail |
| `/ratings?rating_uuid=` | DELETE | Delete a rating |
| `/ratings/spoiler-visibility` | GET | Layout auth (fetch visible media UUIDs for spoiler protection) |
| `/ratings/history-start` | GET | Settings page, Recommendations tab (non-guests): every rating in the order rated, with the detected and the chosen history start (10.4) |
| `/ratings/history-start` | PUT | Settings page, Recommendations tab: start the history at a rating, or `null` for the detected start; answers 204, and the card moves its own pick |
| `/watchlist/media-tags` | GET | Layout auth + after any watchlist mutation (bookmark icon-state + per-media list color + the bookmark's tooltip: list, priority, date added); the Galaxy's Find picks read its priority |
| `/watchlist/tags` | GET | Login (layout) + the watchlist **Lists** tab on mount + dialogs. Not on every `/watchlist` visit: only that tab reads the per-list entry counts, and it mounts on demand |
| `/watchlist/tags` | POST | Watchlist Lists tab (create a list) |
| `/watchlist/tags?uuid=` | PATCH | Watchlist Lists tab (rename / recolor a list) |
| `/watchlist/tags?uuid=` | DELETE | Watchlist Lists tab (delete a non-default list; `?reassign_entries=` moves entries to the default list vs cascade) |
| `/watchlist/tags/empty?uuid=` | POST | Watchlist Lists tab (clear a list's entries, keep the list) |
| `/watchlist/items` | GET | Watchlist page load (all entries, wide projection for the list + grid) |
| `/watchlist/media?media_uuid=` | GET | WatchlistDialog (the existing entry, `entry: null` when not listed) |
| `/watchlist/media?media_uuid=` | PUT | Media page / dialog (create or update a watchlist entry) |
| `/watchlist/media?media_uuid=` | DELETE | Media page / dialog (remove a watchlist entry) |
| `/watchlist/anime?anime_uuid=` | GET | BulkWatchlistDialog (prefill: this anime's entries + which media of the selection, passed as `media_uuids`, a bulk note lands on) |
| `/watchlist/bulk` | PUT | Anime page bulk add/update (hero bookmark + media-table select-mode) |
| `/watchlist/bulk-delete` | POST | Anime page bulk remove (hero remove-all + media-table select-mode) |
| `/users/settings` | GET | Layout auth (fetch user settings) |
| `/users/settings` | PUT | Settings page (update preferences) |
| `/users/export?format=json\|csv` | GET | Settings page (data export download — flat media-level rows, filename includes username + date) |
| `/users/account` | DELETE | Settings page (account deletion with password) |
| `/admin/stats/overview` | GET | Admin Overview tab (aggregate catalog + job health + activity counters + the recommender's audit) |
| `/admin/jobs` | GET | Admin Jobs Log tab (paginated all-jobs list with status/kind/user/date filters); Backups card (`?kind=backup`, the running backup behind its spinner) |
| `/admin/jobs/detail?job_uuid=` | GET | Job detail page load (12.1d), and again when the uuid changes. Not polled — the page's 1s timer only advances the rendered Duration |
| `/admin/curation/pending-counts` | GET | Polled by JobBell each tick when user role is admin; drives the pinned reminder + badge contribution |
| `/admin/registration-tokens` | GET | Admin page (list all tokens) |
| `/admin/registration-tokens` | POST | Admin page (create token) |
| `/admin/registration-tokens?uuid=` | DELETE | Admin page (delete unused token) |
| `/admin/backups` | GET | Admin page Backups card (list dumps) |
| `/admin/backups` | POST | Admin page Backups card "Create backup" — enqueues a `backup` job and returns 202; bell tracks progress, dump list auto-refreshes on succeeded |
| `/admin/galaxy/rebuild` | POST | The Galaxy tab's admin card "Rebuild map" (username confirmation) — enqueues a `galaxy_rebuild` job and returns 202; the bell tracks it |
| `/admin/backups/download?filename=` | GET | Admin page Backups card (download dump) |
| `/admin/backups?filename=` | DELETE | Admin page Backups card (delete dump) |
| `/admin/backups?filename=` | PATCH | Admin page Backups card (rename / pin a dump; blank name unpins) |
| `/admin/backups/restore?filename=` | POST | Admin page Backups card (restore with username confirm; backend auto-takes a pre-restore snapshot) |
| `/admin/backups/upload` | POST | Admin page Backups card (multipart upload of a `.dump` file) |
| `/admin/merge-candidates` | GET | Admin page Merge Candidates card (list pending duplicates) |
| `/admin/merge-candidates/merge?uuid=` | POST | Admin page Merge Candidates card (merge B into A, delete B) |
| `/admin/merge-candidates/dismiss?uuid=` | POST | Admin page Merge Candidates card (mark as reviewed-not-duplicate) |
| `/admin/merge-candidates/backfill` | POST | Admin page Merge Candidates card "Re-run detection" — re-runs existing × existing detection without a container restart (post-restore workflow) |
| `/admin/merge-candidates/dismissed` | GET | Merge Candidates card's dismissed-decisions section (list previously dismissed rows) |
| `/admin/merge-candidates/delete?uuid=` | POST | Dismissed-decisions section — forget a dismissal so the candidate can resurface (click-to-arm, no body) |
| `/admin/split-candidates` | GET | Admin page Split Candidates card (list pending disjoint-franchise rows) |
| `/admin/split-candidates/split?uuid=` | POST | Admin page Split Candidates card (split clusters into separate anime, re-parent media) |
| `/admin/split-candidates/dismiss?uuid=` | POST | Admin page Split Candidates card (mark as reviewed-keep-bundled) |
| `/admin/split-candidates/backfill` | POST | Admin page Split Candidates card "Re-run detection" — re-runs disjoint-franchise detection across the catalog |
| `/admin/split-candidates/dismissed` | GET | Split Candidates card's dismissed-decisions section (list previously dismissed rows) |
| `/admin/split-candidates/delete?uuid=` | POST | Dismissed-decisions section — forget a dismissal so the candidate can resurface (click-to-arm, no body) |
| `/admin/delete-candidates` | GET | Admin page Delete Candidates card (list entries proposed for removal) |
| `/admin/delete-candidates/remove?uuid=` | POST | Admin page Delete Candidates card — delete the media (and its anime if it was the last one), optionally blacklisting the MAL id (username confirmation) |
| `/admin/delete-candidates/dismiss?uuid=` | POST | Admin page Delete Candidates card (mark as reviewed-keep-it) |
| `/admin/delete-candidates/backfill` | POST | Admin page Delete Candidates card "Re-run detection" — re-runs the low-signal pass across the catalog |
| `/admin/delete-candidates/dismissed` | GET | Delete Candidates card's dismissed-decisions section (list previously dismissed rows) |
| `/admin/delete-candidates/delete?uuid=` | POST | Dismissed-decisions section — forget a dismissal so the candidate can resurface (click-to-arm, no body) |
| `/admin/finished-anime` | GET | Admin Completion tab (list story-complete anime) |
| `/admin/finished-anime?anime_uuid=` | POST | Admin Completion tab (mark anime story-complete) |
| `/admin/finished-anime?anime_uuid=` | DELETE | Admin Completion tab (remove story-complete flag) |
| `/auth/register` | POST | Registration page |
| `/auth/refresh` | POST | Session tick (1.6) — silently re-issues the token while the user is active, before the idle countdown can start |
| `/maintenance/status` | GET | Polled by MaintenanceBanner on every page (1.5) (no auth) |
| `/jobs/scrape` | POST | `/library/add` form submission (enqueues a `user_scrape` job; restricted users rejected by role check) |
| `/jobs/mine` | GET | Polled by JobBell (2.1) (active + recently-finished jobs for the current user) |
| `/library/recent` | GET | `/library/add` recent-additions panel (global feed of recently-saved anime) |
| `/admin/jobs/schedule-sweep` | POST | Coolify cron only — bearer token authenticated, enqueues a delayed `update_sweep` |
| `/admin/jobs/schedule-seasonal` | POST | Coolify cron only — bearer token authenticated, enqueues a delayed `seasonal_sweep` |
| `/admin/jobs/schedule-upcoming` | POST | Coolify cron only — bearer token authenticated, enqueues a delayed `upcoming_sweep` (next season) |
| `/admin/jobs/schedule-recommender` | POST | Coolify cron only — bearer token authenticated, enqueues a delayed `recommender_refresh` |
| `/admin/jobs/schedule-nightly` | POST | Coolify cron only — bearer token authenticated, combined daily entry: what it enqueues on which night is [jobs](../../docs/features/jobs.md#scheduling) |

---

## 14. Error States

| Scenario | Expected Behavior |
|----------|-------------------|
| Login with wrong credentials | Red error message below form |
| Login network failure | "An unexpected error occurred." |
| Expired/invalid token on page load | Redirect to `/login` |
| Search API failure | Red error message on search page |
| Opening a search link that is damaged, or predates a breaking change to the search | A message asking to search again, in place of the results |
| Filter options fetch failure | Logged to console, search still works |
| Media detail load failure | Red error message centered on page |
| Rating save failure | Red error message below rating form |
| Rating delete failure | Red error message below rating card |
| Account deletion wrong password | "Invalid password." error below form |
| Account deletion network failure | "Failed to delete account." error below form |
| A read the server doesn't start answering within 30 s | Fails as a network error would: the page shows its error (the search pages say "The server took too long to answer."), a poll tries again at its next tick, and the load after a sign-in falls back to the default settings |
| A connection fails, or a read times out (row above) | A yellow "Can't reach the server. Retrying…" banner in the sticky header on every page, `/login` and `/register` included, below the maintenance banner, which checks faster meanwhile (1.5). It goes as soon as the server answers again, during a maintenance window too, when the maintenance banner takes over. A page's request that fails while others are being answered shows only the page's own error |
| The server hits an error it has no handler for | A 500 "Something went wrong on the server.", which a page shows wherever it shows the server's own error text. No can't-reach banner, because the server answered |
| Any API call returns 503 `{maintenance: true}` | Token cleared, `maintenanceRefresh` bumped (so the global banner refetches in ms), hard-navigate to `/login` if not already there. The sticky global banner conveys the state. |
| `/auth/login` during maintenance | 503 silently swallowed by the form catch (no inline error). The global banner is the only signal. Submit not disabled, retry later. |
| Duplicate backup upload | 409 "This dump is identical to an existing backup: '<filename>'." — the new upload is discarded |
| Backup upload >1 GB | 413 "That is too large to send." |
| Backup upload that is no dump | 422 "The uploaded file can't be read as a backup: <pg_restore's reason>" |
| Restore of a corrupt dump | Restore button is disabled on rows with the corrupt badge. A schema-outdated dump stays restorable — rolling the schema back is a legitimate, if drastic, admin choice, and the badge + tooltip say so |
