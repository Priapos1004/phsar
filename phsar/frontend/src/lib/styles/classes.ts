/** Shared Tailwind class strings for reuse across components */

// Layout
// The content pages' shared width (rules/frontend.md, "Pages share one width").
// Wider from 2xl, where 1024px would leave half of a 1920 screen empty.
export const pageWidth = 'mx-auto max-w-5xl 2xl:max-w-7xl';
// The user-menu pages' width (rules/frontend.md, "Pages share one width").
export const panelWidth = 'mx-auto max-w-3xl';
// Below 360px a container drops its own gutter: a detail card's rows need the width, and
// `main`'s 16px then puts every page the same distance from the edge.
export const container = `${pageWidth} px-4 max-xs:px-0`;
// `main`'s side gutter, which never narrows: a card closer than 16px to the edge looks cramped.
export const mainGutter = 'px-4 sm:px-8';
// The navbar's: `main`'s, halved below 360px, where the navbar needs the room for its bell.
export const pageGutter = `${mainGutter} max-xs:px-2`;
// `main` on an auth page: the gradient and the centred card, in normal flow so the document
// scrolls natively — a fixed overlay keeps a phone's address bar from collapsing.
export const authScreen = `min-h-dvh bg-gradient-to-br from-[var(--auth-gradient-from)] via-[var(--auth-gradient-via)] to-[var(--auth-gradient-to)] flex justify-center items-start pt-20 pb-8 ${mainGutter}`;
export const sectionSpacing = 'space-y-8';
// The galaxy map's box, and its loading skeleton's. Never taller than a landscape phone shows
// under the navbar's 4rem, so the map fits whole and leaves page to scroll by: a drag on the
// map pans it. `galaxyMapFloor` is the 420px, for the map's script.
export const galaxyMapHeight = 'h-[70vh] min-h-[min(420px,100svh_-_6rem)]';
export const galaxyMapFloor = 420;
// Tailwind's breakpoints as media queries, for what a class can't switch (a placeholder, a
// chart's size). In rem, as Tailwind's own, so a larger default font moves both together.
export const smUp = 'min-width: 40rem';
export const twoXlUp = 'min-width: 96rem';
// A page's navigation links above its content: they can share one line, so they share one look.
// No margin of its own — `BackLink`'s row owns the gap below them.
export const pageNavLink = 'inline-flex items-center gap-1.5 text-sm text-white/70 hover:text-white transition';
// A pill button on the dark page: the ratings Statistics sub-nav and the Grid / Table toggle
// (ViewToggle) share it, so switching between the tabs never moves the control row.
export const pagePill = 'px-3.5 py-1.5 rounded-full text-sm border transition-colors';
export const pagePillOn = 'border-primary bg-primary/15 text-primary font-medium';
export const pagePillOff = 'border-white/15 text-white/60 hover:text-white hover:border-white/30';

// A headline figure over its label, in the ratings and the watchlist overviews. ×1.25 from 2xl,
// where the page widens by the same factor.
export const statFigure = 'text-2xl 2xl:text-3xl font-bold text-card-foreground';
export const statLabel = 'text-sm 2xl:text-base text-muted-foreground';

// The detail heroes (/anime, /media): the cover beside the details from md, and the stats grid,
// whose four columns wait for lg — at md the cover takes ~85px from each.
export const heroBody = 'relative flex flex-col md:flex-row gap-6 p-6 max-xs:p-4';
export const heroStats = 'grid grid-cols-2 lg:grid-cols-4 gap-3 pt-1';
// The title and its icon actions. While the hero is stacked (below md, heroBody's switch) the
// actions are a centered row under the cover, so the title never gives up width to them on a
// phone. Reversed rather than reordered in the DOM, so the h1 is still read first. In that row
// the buttons get room between them, so they read as a row under the cover, and the -mt-2 takes
// back part of heroBody's gap-6 so the row sits evenly between cover and title. Beside the
// title they stay a tight corner cluster.
export const heroHeader =
	'flex flex-col-reverse gap-2 max-md:-mt-2 md:flex-row md:items-start md:justify-between md:gap-4';
export const heroActions = 'flex shrink-0 items-start gap-6 self-center md:gap-0 md:self-auto';

// MediaInfo
export const mediaInfoGrid = 'grid grid-cols-1 lg:grid-cols-2 gap-4';

// Badge colors (color only — composable with size variants)
export const badgeMediaTypeColor = 'bg-green-100 text-green-800';
export const badgeRelationTypeColor = 'bg-blue-100 text-blue-800';
export const badgeGenreColor = 'bg-primary/10 text-primary';
export const badgeAgeRatingColor = 'bg-orange-100 text-orange-800';
// On-hold watch status (amber) — shared so RatingCard + RatingsOverviewStats can't drift.
export const badgeOnHold = 'bg-amber-100 text-amber-800 border-amber-200';
// Dropped watch status (solid rose) — same visual weight as on-hold, for the ratings
// list where the translucent built-in `destructive` variant read too faint.
export const badgeDropped = 'bg-rose-100 text-rose-800 border-rose-200';
// Story-complete (emerald).
export const badgeComplete = 'bg-emerald-100 text-emerald-800 border-emerald-200';

// A detail hero's status badge box, which the airing badge and Story Complete share: one row,
// so one height.
export const heroBadge = 'mt-1.5 px-2.5 py-1 rounded-md border';

// Airing state, by the four-way cascade's tone (`airingStatusParts`), which the anime + media
// heroes render and the share card rasterizes; `airing` also bands a tile's footer whose line is
// about a season airing now (`PosterCard`). `finished` carries `border-transparent` so every
// state keeps one box size beside the others' borders.
// NOTE: these are exported into a PNG, so they must stay inside the rasterizer-safe subset —
// solid tints only, no fractional-alpha `color-mix` (which can fail to reparse in the clone).
export const airingBadge = {
	airing: 'bg-green-100 text-green-800 border-green-200',
	unaired: 'bg-yellow-100 text-yellow-800 border-yellow-200',
	upcoming: 'bg-blue-100 text-blue-800 border-blue-200',
	finished: 'bg-muted text-muted-foreground border-transparent',
};

// The reasons tooltip's badges for why an anime reads hot (`HOT_BADGE`): `airingBadge`'s hues as
// solid fills under white text. The tooltip's surface takes a tint of the theme's primary
// (`--tooltip-surface`), so a pale badge of the same hue — the green theme's airing, the blue
// theme's upcoming — would vanish into it; a 700 fill reads on every theme.
export const hotBadge = {
	airing: 'bg-green-700 text-white',
	soon: 'bg-blue-700 text-white',
};

// Watchlist readiness, on the anime cards and the Status filter chips. Distinct HUES
// rather than shades of one: green for "go", orange for "there's a wait ahead", blue for
// "announced, not out" (the reading `airingBadge.upcoming` above already gives blue). Grey is
// not available to them — `mutedPill` sits right beside the badge, and an unselected chip
// is already `bg-muted`, so a grey "on" state reads as a slightly darker grey.
// Borderless: these compose with `readyPill`, whose box has no border.
export const badgeReadyStandalone = 'bg-emerald-100 text-emerald-800';
export const badgeReadyHot = 'bg-orange-100 text-orange-800';
export const badgeReadyWaiting = 'bg-blue-100 text-blue-800';

// "How you rated similar titles" comparison badges: a neighbor's attribute
// vs your current selection. Green = neighbor higher, red = neighbor lower (quality attrs),
// blue = differs (categorical), warm cream = matches your pick exactly, and neutral keeps the
// plain secondary grey for "you haven't set this" (so a real match reads distinctly from
// unset). Light tints to read on the bg-card neighbor rows; override the Badge's secondary
// variant via tailwind-merge.
export const badgeAttrHigher = 'bg-emerald-100 text-emerald-800 border-emerald-200';
export const badgeAttrLower = 'bg-rose-100 text-rose-800 border-rose-200';
export const badgeAttrDiffers = 'bg-sky-100 text-sky-800 border-sky-200';
export const badgeAttrMatch = 'bg-amber-50 text-amber-700 border-amber-200';
export const badgeAttrNeutral = '';

// Badge defaults for normal-sized contexts (hero card, search cards)
const badgeSize = 'text-sm h-auto px-2.5 py-0.5';
export const badgeMediaType = `${badgeMediaTypeColor} ${badgeSize}`;
export const badgeRelationType = `${badgeRelationTypeColor} ${badgeSize}`;
export const badgeGenre = `${badgeGenreColor} ${badgeSize}`;
export const badgeAgeRating = `${badgeAgeRatingColor} ${badgeSize}`;

// Card glass effect: translucent, without `backdrop-blur` (rules/frontend.md, "A surface
// repeated per card takes no backdrop-blur"). For surfaces over the smooth body gradient,
// where a blur shows nothing.
export const cardGlass = 'bg-card/80';

// An icon inline with text (a score's star, a watch time's clock): the theme colour as a
// solid outline over a tinted fill, so it follows the theme the way an emoji cannot.
// Inline because Tailwind's preflight makes an svg a block; sized in em to match the text
// it sits in; the fill tints `currentColor`, so a caller overriding `color` moves both.
// `glassTint` is the colouring alone, for an icon sized by its own slot.
export const glassTint = 'text-primary fill-current/25';
export const glassIcon = `inline-block size-[1.15em] align-[-0.2em] ${glassTint}`;

// The pill naming the one season a list is pinned to, and the card standing in for a list
// that can't be shown.
export const seasonPill = 'whitespace-nowrap rounded-full bg-white/10 px-2.5 py-0.5 text-xs font-medium text-white/70';
export const noticeCard = 'rounded-xl border border-white/10 bg-card/40 px-4 py-6 text-sm text-white/60';

// A marker's backing on a cover. Opaque rather than translucent glass: Safari paints a lazy
// cover a moment after the card, and a translucent square reads lighter over the bare card
// until it does, then darker over the poster.
export const coverChip = 'bg-neutral-800';
// A dot's ring on a cover: opaque for the same reason, and white so a dot of any list colour,
// black included, stands off a dark poster.
export const coverDotRing = 'ring-2 ring-white';

// The watchlist bookmark's backing square, top-right on a cover. Fixed square + flex
// centre so the inline SVG sits dead-centre.
export const coverBookmark = `absolute top-1 right-1 flex size-6 items-center justify-center rounded-md ${coverChip}`;

// Read-only score circle (the rating shown on the media page + the share card).
// Size is composed at the call site; the editable ScoreDial keeps its own chrome
// since it wraps an input.
export const scoreCircle =
	'rounded-full bg-primary/10 border-2 border-primary/30 flex items-center justify-center shrink-0';

// Small muted "pill" for a secondary label under a card title (main/side breakdown,
// relation type) — shared by the ratings + watchlist grid cards so they can't drift.
// Layout margin (e.g. `mt-auto`) is composed at the call site.
// The two pills sit side by side under a card title, so they share one box literally
// rather than by agreement — any difference in padding, radius or border would show up
// as a height mismatch. No border on either: adding one to `readyPill` alone makes it 2px
// taller than the pill beside it.
const pillBox = 'w-fit rounded px-1.5 py-0.5 text-[11px]';
export const mutedPill = `${pillBox} bg-muted text-muted-foreground`;
// Tint composed at the call site from `READY_BADGE` (utils/watchlist).
export const readyPill = `${pillBox} font-medium`;

// On-card filter chips: one shape, one resting state, so the sibling filter UIs stay
// parallel. Inactive text is card-foreground, never the light page `foreground`.
// `chipOn` is the plain selected fill; a group with its own accent composes its own.
// `chipGroup` boxes a group to the TagSelect's height so the filters line up.
export const chip = 'px-3 py-1.5 rounded-lg text-sm font-medium transition-colors inline-flex items-center gap-1.5 border border-transparent';
export const chipOn = 'bg-primary text-white shadow-sm';
export const chipOff = 'bg-muted text-card-foreground/70 hover:bg-muted/70';
export const chipGroup = 'bg-card/80 backdrop-blur border border-input rounded-xl px-2 min-h-[48px] flex flex-wrap items-center gap-1.5 py-1.5';

// A control on the dark page surface, outlined like `PillToggle`'s container.
export const pageControl = 'rounded-full border border-white/15 bg-transparent text-white/80 hover:text-white';

// A toggle that, below sm, takes the rest of its row and shares it equally between its
// options — a phone's segmented control. A long scale (Top's percent presets) overflows a
// 320px screen at its natural width.
export const stretchOnPhone = 'max-sm:flex-1 max-sm:min-w-0 max-sm:*:flex-1 max-sm:*:px-1';
// A label beside its control, stacked over it on a phone — the control then spans the width,
// a fixed-width one included (`*:w-full` beats its own `w-*`).
export const stackOnPhone = 'max-sm:w-full max-sm:flex-col max-sm:gap-1 max-sm:*:w-full';

// A settings row: its label on the left, its control on the right, stacked on a phone. Every
// settings card's rows share it, so they stay aligned.
export const settingRow = `flex items-center justify-between gap-4 ${stackOnPhone}`;

// A list inside a card that stops growing and scrolls, so a long one can't push what
// sits below it off the screen. `pr-1` keeps rows clear of the scrollbar.
export const scrollList = 'max-h-72 overflow-y-auto pr-1';

// A Field | Was | Now table. `table-fixed` with the caller's colgroup: an auto table sizes to
// its content, and a long cover_image URL would push it out of the card. Values wrap rather than truncate — a cover_image diff differs mid-URL, so clipping
// hides what changed. Callers colour the field cell, so it reads as a label above its values.
// Below sm a row takes two lines — the field across, Was and Now side by side under it — since a
// 160px field column would leave each value ~45px at 375.
export const diffTable =
	'w-full text-sm table-fixed max-sm:block max-sm:[&_thead]:block max-sm:[&_tbody]:block max-sm:[&_tr]:grid max-sm:[&_tr]:grid-cols-2 max-sm:[&_th:first-child]:hidden max-sm:[&_td:first-child]:col-span-2 max-sm:[&_td:first-child]:pb-0';

// A field's label in the filter sheet.
export const fieldLabel = 'text-sm font-medium text-card-foreground';

// A label that opens a tooltip (the Tooltip's span brings the help cursor). The label's font
// size sits on its parent, so the line box matches a plain label's beside it. An underline,
// not a bottom border, so a wrapped label is underlined under each line's text; in the
// label's own colour, so it reads on every surface.
export const tooltipHint = 'underline decoration-dotted decoration-current/40 underline-offset-2';

// A 32px touch target centred on a small control, invisible, so a near miss still lands
// without the control looking any bigger. Hangs off the control, which must be positioned —
// `relative` at the site, never here, where it would fight an `absolute` one — and an
// `overflow-hidden` ancestor cuts it back to that ancestor's box.
export const hitArea = 'after:absolute after:top-1/2 after:left-1/2 after:size-8 after:-translate-1/2';

// The count bubble on an icon button's corner, composed onto a positioned button.
export const countBadge =
	'absolute -top-0.5 -right-0.5 min-w-4 h-4 px-1 rounded-full bg-primary text-primary-foreground text-[10px] font-bold flex items-center justify-center';

// Ghost/icon button tinted destructive (delete, clear-filters, discard) — the hover keeps the
// destructive color and adds a faint destructive wash. Composed with any layout classes at the site.
export const btnGhostDestructive = 'text-destructive hover:text-destructive hover:bg-destructive/10';
