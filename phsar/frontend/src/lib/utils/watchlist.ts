// Constants and helpers the watchlist's components share.
import { buildColorWheel } from '#lib/utils/color.ts';
import { formatShortDate } from '#lib/utils/formatString.ts';
import type { WatchlistMediaTag } from '#lib/types/api.ts';
import * as cls from '#lib/styles/classes.ts';
import type { ReadyFilterKey, ReadyStatus } from '#lib/utils/watchlistReady.ts';
import type { WatchtimeKey } from '#lib/utils/watchlistStats.ts';

export const PRIORITY_OPTIONS = [
	{ value: 1, label: 'High' },
	{ value: 2, label: 'Medium' },
	{ value: 3, label: 'Low' },
] as const;

export function priorityLabel(p: number): string {
	return PRIORITY_OPTIONS.find((o) => o.value === p)?.label ?? 'Low';
}

/** What a bulk dialog can prefill from the entries it is about to rewrite.
 *
 *  A field comes back set only when every entry already agrees on it; when they
 *  diverge it is `undefined` and the dialog asks the user to pick, because a bulk
 *  write applies one value to all and silently picking a winner is how an entry's
 *  priority gets downgraded on its way to another list. The counts drive the
 *  heads-up copy ("these span 2 lists"). */
export function uniformEntryFields(entries: { priority: number; tag: { uuid: string } }[]): {
	tagUuid?: string;
	priority?: number;
	tagCount: number;
	priorityCount: number;
} {
	const tagUuids = new Set(entries.map((e) => e.tag.uuid));
	const priorities = new Set(entries.map((e) => e.priority));
	return {
		tagUuid: tagUuids.size === 1 ? [...tagUuids][0] : undefined,
		priority: priorities.size === 1 ? [...priorities][0] : undefined,
		tagCount: tagUuids.size,
		priorityCount: priorities.size,
	};
}

// Join an anime's per-media notes for the grid/table hover tooltip: one note per line with a
// divider rule between them. Single-sourced so the grid card + table render the same tooltip
// (both pair it with `contentClass="whitespace-pre-line"` so the newlines actually break).
export function joinNoteTexts(texts: string[]): string {
	return texts.join('\n──────────\n');
}

/** An entry as a bookmark's tooltip reads it: the store's (`WatchlistMediaTag`) and the
 *  page's (`WatchlistItem`) both fit. */
export type ListedEntry = Pick<WatchlistMediaTag, 'tag_uuid' | 'tag_name' | 'tag_color' | 'priority' | 'added_at'>;

/** One line of a bookmark's tooltip: a list, and what follows its name. */
export interface ListLine {
	name: string;
	color: string;
	detail: string;
}

/** A watchlist tooltip's lines, one per list (`WatchlistTooltipBody` draws them). `withPriority`
 *  is false where the surface shows the priority already; what each surface says is
 *  USER_FLOWS 5.1, 5.2 and 9.2.
 *
 *  Lists in first-seen order, which is the order `tagGradient`'s bands run in, so the colours
 *  taken from them and the lines agree. An anime takes each list's best priority,
 *  as the page and the recommender read it, and counts its media on each when it has several
 *  listed, so a one-media anime reads as a media does. */
export function listLines(entries: ListedEntry[], withPriority: boolean): ListLine[] {
	const lists = new Map<string, { name: string; color: string; priority: number; count: number }>();
	for (const e of entries) {
		const l = lists.get(e.tag_uuid);
		if (l) {
			l.priority = Math.min(l.priority, e.priority);
			l.count++;
		} else lists.set(e.tag_uuid, { name: e.tag_name, color: e.tag_color, priority: e.priority, count: 1 });
	}
	return [...lists.values()].map((l) => ({
		name: l.name,
		color: l.color,
		detail: (withPriority ? ` · ${priorityLabel(l.priority)} priority` : '') + (entries.length > 1 ? ` (${l.count})` : ''),
	}));
}

/** "Added Mar 4, 2026", or "First added …" over entries added on several days, dated from
 *  their earliest. Days as the viewer reads them: entries added on one day read as one add.
 *  ISO timestamps compare as strings. */
export function entriesAddedLabel(entries: ListedEntry[]): string {
	let [earliest, latest] = [entries[0].added_at, entries[0].added_at];
	for (const { added_at } of entries) {
		if (added_at < earliest) earliest = added_at;
		if (added_at > latest) latest = added_at;
	}
	const first = formatShortDate(earliest);
	return `${first === formatShortDate(latest) ? 'Added' : 'First added'} ${first}`;
}

// A `background` value for a set of tag colors: a single solid color, or — for an anime
// spanning several lists — a HARD-STOP gradient (crisp equal bands, not a fuzzy blend) so
// each list's color stays identifiable.
export function tagGradient(colors: string[]): string {
	if (colors.length <= 1) return colors[0] ?? '#888888';
	const n = colors.length;
	const stops = colors.map((c, i) => `${c} ${((i / n) * 100).toFixed(2)}% ${(((i + 1) / n) * 100).toFixed(2)}%`);
	return `linear-gradient(135deg, ${stops.join(', ')})`;
}

/** Lucide's bookmark glyph. A copy: the icon's entry exports only the component (its types
 *  declare `__iconData`, which the build then fails to find), so
 *  `watchlist-bookmark-icon.test.ts` holds it to the glyph lucide renders. */
export const BOOKMARK_PATH =
	'M17 3a2 2 0 0 1 2 2v15a1 1 0 0 1-1.496.868l-4.512-2.578a2 2 0 0 0-1.984 0l-4.512 2.578A1 1 0 0 1 5 20V5a2 2 0 0 1 2-2z';

/** The bookmark's silhouette as a CSS mask, which a multi-list bookmark paints its
 *  `tagGradient` through. A mask rather than an SVG gradient, so the many bookmarks on a
 *  page share no gradient ids. It stands unquoted inside `url()` because the svg quotes with
 *  `"`, which `encodeURIComponent` escapes; a `'` or a parenthesis it would leave bare. */
export const BOOKMARK_MASK = `url(data:image/svg+xml,${encodeURIComponent(
	`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="${BOOKMARK_PATH}" fill="black"/></svg>`,
)}) center/contain no-repeat`;

// Per-priority accent (text + a matching border tint) for the grid band headers + chips.
export const PRIORITY_ACCENT: Record<number, { text: string; dot: string }> = {
	1: { text: 'text-red-400', dot: 'bg-red-500' },
	2: { text: 'text-amber-400', dot: 'bg-amber-500' },
	3: { text: 'text-sky-400', dot: 'bg-sky-500' },
};

// How each readiness verdict renders on an anime-grain card/row, keyed by `ReadyStatus`
// so adding a verdict is a type error here until it is given a look. `ready` maps to
// undefined — no badge. Tints come from `styles/classes`, with the rest of the badge
// palette. The rules that produce these verdicts live in `utils/watchlistReady`.
interface ReadyBadge {
	label: string;
	class: string;
	title: string;
}

export const READY_BADGE: Record<ReadyStatus, ReadyBadge | undefined> = {
	ready: undefined,
	standalone: {
		label: 'Standalone',
		class: cls.badgeReadyStandalone,
		title: 'Long enough to watch on its own, even with the franchise still going',
	},
	hot: {
		label: 'Hot',
		class: cls.badgeReadyHot,
		title: "Airing now or returning next season — you can't binge it whole yet",
	},
	waiting: {
		label: 'Waiting',
		class: cls.badgeReadyWaiting,
		title: "Everything listed is watched — the rest hasn't aired",
	},
};

// The Status filter chips, selected-state styling included. Two of them describe the same
// verdict a badge does, so they read their label AND their tint off it rather than
// restating either — a chip and the cards it admits must not name or colour that verdict
// differently.
//
// A selected chip's fill is one of those fixed hues rather than `bg-primary`: a theme
// token is whatever the active theme makes it, so under the Ocean theme a primary-filled
// chip and a blue one are the same chip twice.
//
// Ready has no badge and borrows Standalone's green — it is the chip that admits
// standalone anime, so the two read as one family.
export const READY_FILTERS: (ReadyBadge & { key: ReadyFilterKey })[] = [
	{
		key: 'ready',
		label: 'Ready',
		title: 'Something to watch now, with no season airing or due next season',
		class: cls.badgeReadyStandalone,
	},
	{ key: 'hot', ...READY_BADGE.hot! },
	{ key: 'waiting', ...READY_BADGE.waiting! },
];

// The Status ⓘ's key: the Ready chip, then every badge — Standalone included, which has no chip
// and whose card badge sits in a link (rules/frontend.md, "Tooltips").
export const READY_KEY: ReadyBadge[] = [
	READY_FILTERS.find((f) => f.key === 'ready')!,
	...Object.values(READY_BADGE).filter((b): b is ReadyBadge => b !== undefined),
];

// One teal ramped by weight, so a long anime is spottable without reading the number. Teal
// because it collides with no `.theme-*` primary; not `scoreColor`'s ramp, which means
// "how good"; not the priority accents `PRIORITY_ACCENT`
// owns one chip group over.
//
// `fill` and `text` are the SAME shade per band — the card badge needs a background to sit
// on artwork, the table column has none to fight. One line each because they must not
// drift, and `tests/watchlist-stats` walks the pair.
//
// Labels are the bounds themselves rather than Short/Medium/Long, so a chip reads without
// opening the filter bar's ⓘ. That ⓘ prints each `title` after its label, so a title
// glosses the bound rather than restating it.
export const WATCHTIME_FILTERS: { key: WatchtimeKey; label: string; fill: string; text: string; title: string }[] = [
	{ key: 'short', label: '< 5h', fill: 'bg-teal-400 text-white', text: 'text-teal-400', title: 'About a 12-episode season or less' },
	{ key: 'medium', label: '5–10h', fill: 'bg-teal-600 text-white', text: 'text-teal-600', title: 'One or two seasons' },
	{ key: 'long', label: '> 10h', fill: 'bg-teal-800 text-white', text: 'text-teal-800', title: 'A long haul' },
];

/** A band's two renderings, or the neutral pair when the runtime is unknown — N/A is
 *  absence of data, not a fourth size. */
export function watchtimeTint(bucket: WatchtimeKey | null): { fill: string; text: string } {
	const f = WATCHTIME_FILTERS.find((x) => x.key === bucket);
	// Colour only, like every other tint here — the call site composes `readyPill` for the
	// box, so returning `mutedPill` would emit that box's classes twice.
	return f ? { fill: f.fill, text: f.text } : { fill: 'bg-muted text-muted-foreground', text: 'text-muted-foreground' };
}

// The color a new custom list starts on — taken straight from a wheel cell (a vivid blue)
// so it's always pre-selected in the picker AND clickable again to restore. A hardcoded hex
// outside the wheel couldn't be re-selected without refreshing the page.
//
// A function, not a const: as a const this built the whole 37-cell wheel at module
// scope, and this module is imported by every surface that renders a bookmark — so
// each of them paid for a value only the list-color picker ever reads.
export function defaultNewTagColor(): string {
	return buildColorWheel()[2][1].hex;
}

// The default "Watchlist" list's reserved orange (mirrors tag_service.DEFAULT_TAG_COLOR).
// The color picker blocks a custom list from picking it, so the default stays visually unique.
export const RESERVED_DEFAULT_TAG_COLOR = '#f97316';
