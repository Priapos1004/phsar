---
description: Frontend conventions and the invariants behind them — for any file under phsar/frontend.
paths: "phsar/frontend/**"
---

# Frontend rules

## Stack conventions

- SvelteKit with **Svelte 5 runes** (`$props()`, `$state()`, `$derived()`, `$effect()`).
- UI primitives come from **shadcn-svelte**.
- Style with **theme tokens** (`bg-card`, `text-primary`, `ring-ring`), never hardcoded
  Tailwind colors — themes override tokens, so a literal color silently ignores the
  user's chosen theme.
- API calls go through the centralized client in `lib/api.ts`; response types live in
  `lib/types/api.ts`. Two deliberate exceptions skip the client's response handling,
  both commented in place: `MaintenanceBanner` reads through `timedFetch`, keeping the
  read timeout, and `shareImage.ts` uses raw `fetch` (cover bytes from MAL's CDN, not
  this API). A query, a row's id above all, goes in the client's `params`, which
  encodes it, never in the path (backend.md's "A row's id goes in the query").
- **The browser floor is `build.target` in `vite.config.ts`.** Call no API newer than it until
  the floor is raised there, with its reason.
- **A repeating request goes through `poll`** (`lib/utils/poll.svelte.ts`), its cadence
  from `POLL_MS`: a hand-rolled `setInterval` overlaps requests slower than its interval
  and keeps polling in a hidden tab. `SessionTimeoutBanner`'s clock is not a poll; its
  header says why.
- **Every import names its file**, extension included: `#lib/api.ts`,
  `#lib/components/ui/button/index.ts`. Anything under `lib/` is imported through
  `#lib/…` (the `imports` field in `package.json`) from anywhere; only the files of one
  shadcn `ui/` component import each other relatively. `import-specifiers.test.ts` holds
  this, the `.js` imports `shadcn-svelte add` writes included.
- **Every package is a devDependency** (`bun add -d`). adapter-node bundles those into
  the build and leaves `dependencies` external, and the image ships no `node_modules`,
  so a package under `dependencies` passes the build and fails in the container: at
  startup, or only on the pages that load it. `dev-dependencies.test.ts` holds this.
- **An inline script carries the nonce**: one written into `app.html` takes
  `nonce="%sveltekit.nonce%"`. The content security policy in `vite.config.ts` blocks any
  other inline script, `eval` and scripts from another host, and says so only in the
  browser console. `app-html.test.ts` holds the nonce.

## An animated `color-mix()` can vanish from the production bundle

In **`app.css`**, a `color-mix()` inside `@keyframes` takes the whole keyframe block
with it: that file's minifier pass emits `color-mix` fallbacks by duplicating the
**rule** holding them, and a keyframe block cannot be duplicated, so it drops the
block instead. The animation then interpolates from whatever the element already
had. Name the colour on `:root` and animate `var(--that)` — `--tooltip-surface` is
the shape.

**Not a blanket ban**: component `<style>` blocks run a different pipeline and keep
theirs today (`AttributeBadges`' `pill-burst` ships whole). That difference is build
configuration, not a language rule, so it is worth re-checking rather than trusting.

Checking means **reading the emitted CSS** — `bun run check`, `bun run test` and
`bun run build` are all green either way, because the build succeeds and simply
emits less than you wrote. Any animation verified only against `bun run dev` is
unverified. `styles/classes.ts` records the other transformation step that mangles
`color-mix`: the share-card rasterizer.

## A surface repeated per card takes no `backdrop-blur`

Each `backdrop-blur` gives its element a backdrop filter of its own, and desktop Safari
drops the sticky navbar's blur once a page holds many of them — a ratings page of hundreds
of cards is enough. So a card, or anything else rendered once per result, takes
`cls.cardGlass` (translucent, unblurred) or a plain fill. A blur belongs on what a page
holds a few of (the search input, a filter button) or over a detailed image (a hero
overlay, a row's paging arrows), where it shows.

Checking needs **desktop Safari on a long page of cards**: Chrome, mobile Safari and a
short local list look right either way.

## Derive what a child's effect reads

A value a child component's `$effect` reads is `$derived` from its sources, never written
by the parent's own `$effect`. A component's top-level effects run after those of the
children its template renders, so the child runs once with the new inputs beside the stale
value. `GalaxyTab.svelte`'s `ranks` is the case.

## Shared components

**Audit every usage before changing one.** Grep for all call sites and review the
contexts first — a change that looks locally correct can be wrong in three other places.

Having done that, prefer changing the component over adding a per-instance override.
Overrides are how one component quietly becomes four variants.

## Parallel pages stay parallel

Pages that are conceptually siblings should present the same concept the same way — the
same formatting for main/side media counts, studios, scores, dates. A second
implementation is how two pages drift into looking like different products.

| Sibling pair | Shared surface |
|---|---|
| `/anime` ↔ `/media` (both take `?uuid=`) | hero, badges, genre chips, studio formatting, bookmark + share affordances |
| `/ratings` ↔ `/watchlist` | list controls, filter lifecycle, card layout, statistics subtab |
| search results: anime view ↔ media view | card layout, badges, score display |

**Before adding a display element to one of a pair, look at its sibling.** If the sibling
already renders that concept differently, either reuse its component or change both. When
planning a large feature, identify which existing components it should reuse *before*
building.

If a pair has a genuine reason to diverge, **raise it for discussion** rather than
deciding alone — divergence is how the pairs drifted apart in the first place.

One divergence is settled and stays: the **rated-coverage marking**
(`utils/ratingCoverage.ts`) is on search, `/ratings`, the Browse tiles and the galaxy panel's covers only. `/watchlist` asks
what you have *not* watched, and its card is already the most heavily overlaid in
the app; the library's recent-additions strip and the detail heroes sit next to
the answer already. Don't add it to them.

## Pages share one width

A page showing anime — the section pages, search, the detail pages — puts its content
in `cls.pageWidth`, which widens at `2xl`, so moving between them never shifts the
edges. The job detail page takes it too: its tables need the width. Always the shared
class, never a literal: the width changes at a breakpoint, and a page with its own copy
would drift from the rest at that one. Search stays two columns at the wider width: its
cards are ranked and text-dense, and a third column would make each narrower than at
1024. The user-menu pages (NavBar's `menuItems`) take the narrower `cls.panelWidth`,
under the same rule.

`cls.container` adds `px-4` inside that width and the section pages' own wrappers don't,
so from 360px up the two sets of edges sit 16px apart a side — too small to see, so don't
unify them. A new page copies the wrapper of the sibling it sits beside.

## Tooltips — pick by what the cursor is over

Never style raw text as a hint. Three mechanisms, and they are the whole set:

| Cursor is over | Use |
|---|---|
| a DOM element | the app `Tooltip` (`lib/components/Tooltip.svelte`) — themed, keyboard-reachable, brings its own Provider |
| a chart canvas | that chart's `option.tooltip`, spreading `chartTooltipStyle` |
| a dense data cell whose text is merely truncated | native `title=` |

The third is not laziness. A per-row app `Tooltip` makes every cell a keyboard tab
stop and mounts a Provider per row, which is why the tables and cover cards use the
native attribute instead.

**Only a children-mode trigger opens on a tap.** A `trigger` snippet stays hover and focus
only, because its tap is the control's action and a bubble left over it would hide what the
action did; a trigger inside a link or a clickable row navigates instead. So an explanation
that must reach a phone goes on text outside both, never on a control. A control that needs
one (a chip, a select) gets an `InfoTip` ⓘ beside its label, and a text label that opens a
tooltip carries `cls.tooltipHint`, the dotted underline that tells a phone it can be tapped.

**A click closes a trigger's tooltip, unless the click changes what the tip says and the page
shows the change at once.** Then the control passes `keepOpenOnClick`, so a pointer still over
it reads the new tip without leaving and coming back: an arm's armed hint, a toggle's next
state. A toggle whose result loads (the search's sort direction) still closes: its
new tip would show before the results it describes.

**A children-mode tooltip inside a link opens and navigates both**, except a marker on a tile —
the reason dot, the watchlist bookmark on a cover or card, the watchlist card's markers and
readiness badge — which takes `insideLink`. Nothing else takes it: a control keeps its tap action.

**A `disabled` control never opens its tooltip.** Where the tip says why it is unavailable (a
guest's bookmark — "Restricted accounts" below), make it inert instead — `aria-disabled` and a
click that checks it — as `HeroIconButton` does. `app.css` gives every `aria-disabled` element
the one dimmed look, and no `hover:` utility fires on it or on a `disabled` one, so a caller
adds no hover guard to either, and no dim to an inert one. One whose tip only names the action (zoom in at the closest zoom, a save while
it runs) may take `disabled`.

## Charts

Every chart sets `emphasis: { disabled: true }`, and every chart **that has a hover**
spreads `chartTooltipStyle` into `option.tooltip`. Neither is type-enforced, so a new
chart only matches its siblings if you copy them across. The score gauges are the
legitimate exception on the tooltip half — there is nothing to hover on a gauge — so
don't "fix" them by adding one.

**A chart `formatter` returns HTML that ECharts writes via `innerHTML`, so Svelte's
escaping never reaches inside it.** Catalog text spliced into one — titles, genre and
studio names — must go through `escapeHtml` (`utils/formatString.ts`). Enum labels,
numbers and ECharts' own `marker` spans are already safe.

**A colour scale is one scale for marks and text** — a score or band number takes its
marks' colour, never a darker text shade, yellow included.

## Titles render in the user's name language

Any user-facing title goes through `resolveTitle(title, name_eng, name_jap, nameLanguage)`.
The romaji `title` is the fallback *inside* that helper, never the thing you render
directly — a raw `title` silently ignores the user's setting.

## A timestamp and a calendar date use different formatters

Which formatter a value takes is decided by its wire shape, not by its name. A
**timestamp** — a Pydantic `datetime`, carrying a time and a zone — is an instant:
`formatShortDate` / `formatShortDateTime`, rendered in the viewer's zone. A
**calendar date** — a Pydantic `date`, arriving bare as `"2026-09-21"`:
`formatAirDate`, or `formatPaddedAirDate` for a past one MAL may have padded, and
never `new Date()` on one, which parses as UTC midnight and renders a day early west
of Greenwich.

Picking wrong is silent, wrong for only some viewers, and invisible to a suite
running in UTC, so guard it by asserting the value never reaches `Date` rather
than by asserting what it rendered: `expectNoDateParsedFromString`
(`tests/fixtures/dates.ts`).

## A toggle's surface decides its component

The exception to "prefer changing the component" above. `SegmentedControl` is the
on-card toggle — muted track, solid thumb — and belongs on the white card surface. A
toggle on the dark page surface is a border-fill pill instead — `PillToggle` and what wraps
it (`GrainToggle`), or `cls.pagePill` where each option is a pill of its own (`ViewToggle`,
the Statistics sub-nav). Same job, different
surface, deliberately two components: unifying them makes one of the two illegible
against its own background.

## A label's shade follows its surface

A secondary label takes its own surface's secondary shade — `text-white/70` on the dark
page, `text-card-foreground/70` on a light card — never one class for both, which is
legible on only one of them. White here is not the hardcoded colour "Style with theme
tokens" forbids: the dark page surface is the same under every theme.

## A phone narrows the layout before it shrinks the text

Below `sm`, a crowded row **stacks** (a label over its control — `cls.stackOnPhone` — a
badge onto the next line) before its text gets smaller, and a card keeps what a list is
scanned by, leaving secondary detail to the detail page rather than squeezing it in. A
long toggle takes `cls.stretchOnPhone`. A tweak for the narrowest phones takes the `xs`
breakpoint (`max-xs:`, below 360px), and a width read in script (`MediaQuery`) its query
from `styles/classes.ts`; never a literal width, so a breakpoint's switches move together.
A layout change that only makes sense at one width stays at that width; every other fix
applies at all of them.

A sortable table keeps every column on a phone and scrolls sideways in its card, so no sort
goes out of reach. A chart never scrolls sideways — that hides the bar ends a comparison
lives in — so a bar chart narrows its label column instead.

A small icon control (a chip's ✕, a close, a retry) carries `cls.hitArea`, so a near miss
on a phone still lands.

A text field keeps 16px below `md`, or iOS Safari zooms the page into it on focus. Give an
`Input` or `Textarea` no text size of its own (it ships `text-base md:text-sm`), and give a
raw `<input>` that same pair.

## A destructive action's confirm is tiered by what it costs to undo

Two tiers, chosen by the cost of being wrong, not by how destructive the verb
sounds; a user's own data takes the confirm the paragraph under the table names:

| Being wrong costs | Use |
|---|---|
| nothing that can't come back or be redone: the state returns, the work can be redone by hand, or what goes is a past copy (a backup dump) | **click-to-arm in place**: the first click arms the control (an icon swaps to a red ✓, a text label to a shorter "Sure?"), a second within ~3s confirms (never the second half of a double-click), and it disarms on its own after |
| live data nothing can bring back, such as catalogue rows, the live galaxy layout, the account or a restore over the database | **type-to-confirm dialog** — the admin's username, or the account password outside admin — repeating at the point of decision what will be destroyed |

There is no confirm/cancel pair for a slip: it guards against one with a second click, as
arming does, and its Cancel adds nothing the auto-disarm doesn't, while the two buttons
cost the row its width on a phone. In the first tier, a confirm/cancel pair naming the
action ("Confirm merge") replaces the arm where the admin may stop to weigh what the row
lays out before confirming, as on the merge (a split undoes it), split and delete
candidates: an arm's timer would disarm under them, and the pair waits for a choice. Its
confirm ignores the second click of a double-click, as an arm does.
Removing a user's own data (ratings, rewatches, watchlist entries or lists) takes a confirm
that names what goes: a dialog of its own, or an arm where the control already sits in a
dialog that shows what it removes (as `WatchlistDialog`'s Remove does).

An arm is `Arm` (`lib/utils/arm.svelte.ts`), drawn on an icon control by `ArmIconButton` and on
a text button by `ArmTextButton`; a pair's confirm takes `confirmClick` from the same module;
and a type-to-confirm is `TypeToConfirmDialog`, with `password` outside admin. Never a new copy of any of them:
hand-written ones drift in their timing, their copy, and when Enter may confirm.

**Gate the API at the same tier.** A confirmation the frontend could fill in on
the user's behalf is not a control, and it reads to the next person as though one
exists — so an ungated action's endpoint takes no confirmation argument at all.

## A control that removes itself hands focus on first

Every bits-ui `Dialog` — the filter sheet included — traps focus, and when the focused
element leaves the DOM the trap moves focus to its first element, without scrolling: a
keyboard user is sent back to the top of the dialog, a screen reader to its close button.
A click focuses the button it lands on, so a control whose own click
removes it triggers this: a chip's ✕, a "Clear all" shown only while something is set, a
"Try again" swapped for "Loading…".

Before the click removes the control, **move focus to an element that stays** (the field
it belonged to, the dialog's main action), or keep the node and change its label or
`disabled` rather than swapping it with `{#if}`. `preventDefault` on `mousedown` covers
the mouse only; a keyboard user still lands on the removed node. A test focuses the
control, clicks it and asserts `document.activeElement` is the survivor. Reproduce in
Chrome or Firefox: Safari never focuses a button on click, so it hides the bug.

## Dialog children that cannot shrink

`Dialog.Content` is a CSS grid, and an implicit `auto` column is floored by its widest
item's min-content width — a single unshrinkable child (a `nowrap` title, a long unbroken
name, an image carrying an aspect ratio) would push the whole dialog past its `max-w-*`.
The primitive carries `grid-cols-1` (a `minmax(0,1fr)` column) so none can. The column then
holds, but a child still
has to fit it: a long word as the next section says, and in a flex row the item that
*holds* truncating text takes `min-w-0` — `truncate` zeroes only its own element's
minimum width, never its parent's.

## A user's string can be one long word

A list name runs to 50 characters with no space; a note can hold a URL, a query anything.
`body` carries `overflow-wrap: break-word` (`app.css`), so such a word breaks at its box's
edge instead of overflowing. Break-word never lowers a box's min-content width, though, so
text that is itself a flex item — a label beside its checkbox, a heading in a wrapping row,
a tooltip's inline-flex content — still pushes its row wide: give that text
`wrap-anywhere`. A control naming a user's string (a chip, a select) truncates instead, the
full string as its `title`.

## A page takes a row's id in the query

`/anime?uuid=`, never `/anime/[uuid]`: a page's path reaches Coolify's analytics as an API
path does, so backend.md's "A row's id goes in the query" holds for pages too, its
closed-set exception included (such as `/browse/[key]`). `route-paths.test.ts` holds it, and its
allowlist takes a new closed-set route.

## Every route titles its own tab

`<svelte:head><title>` per route, formatted `<Page> — Phsar`: page name first, em
dash, "Phsar" in title case. Several Phsar tabs are a normal way to use the app and
the favicon already says which app it is, so the page name is the only thing telling
them apart. `app.html`'s bare `PHSAR` exists so the first paint isn't blank, not as a
fallback to leave in place.

A **detail** page's title is its subject, not its route: bind it through
`resolveTitle` (above) and fall back to a generic `Anime — Phsar` / `Media — Phsar`
only while loading.

## A departure for /login carries where it came from

Never a bare `'/login'` literal. Every involuntary exit is expected to round-trip, and
a literal is how the next one silently stops doing it — nothing fails for a path that
was simply never captured.

| Leaving because | Use |
|---|---|
| the session died, or the backend refused | `captureReturnTarget(url)` — stashes the filters *and* returns the URL |
| the page's own fetch failed and the user clicks "Sign in" | `loginUrlReturningTo(url)` — a plain href, so route only |
| the user **chose** to go: signing out, deleting the account | bare `/login`, plus `clearResume()` |

`captureReturnTarget` owns the ordering that makes the stash correct, so call it
**before** `token.set(null)` and never re-assemble its parts at a call site.

A deliberate departure stays bare: the next person at this browser is not owed the
last person's page.

Consuming a `next` goes through `resolveNext`, always — it is a URL anyone can hand a
user, so an off-origin value is an open redirect pointed at someone who has just typed
their password. A successful sign-in lands wherever `landAfterAuth` says, never through
a plainer `goto`.

## Restricted accounts lose the action, not the affordance

Scale the treatment to what is being withheld:

- **A single control** renders **inert, not hidden** — a dimmed bookmark or a disabled
  select shows the guest what the account could do, so it reads as limited rather than
  as broken.
- **A whole section** gets an **explanatory replacement** instead: the media page swaps
  the rating form for a card saying why, and the watchlist tabs show a muted
  empty-state. A section silently disabled in place would just look dead.

Never leave a guest facing a control that appears live and fails. A request that would
403 is not sent rather than sent and swallowed, since the browser logs a failed request
even when the code catches it — the layout gates its whole per-user load and each page
gates its own fetches — and the backend drops a restricted user's write defensively
rather than trusting any of it.

## UI copy

Say **"anime"**, never "umbrella". That term is internal jargon for the row grouping
media and reads as nonsense to a user. It stays in code, comments and established symbol
names (`AnimeUmbrellaCard`, `umbrella_diff`); this rule governs new user-facing strings.

## The user verifies UI

After a UI-touching change, hand off with a concise **"what to check"** list and wait for
their verdict rather than driving the dev-browser to self-verify — they have the app open.
Offer to look yourself only when genuinely stuck on a bug. A page-by-page pass at fixed
widths runs as `/ui-pass`.
