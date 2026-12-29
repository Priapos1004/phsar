import { describe, it, expect } from 'vitest';
import { watchlistItem as item, NOW } from './fixtures/watchlistItem.ts';
import { buildWatchlistView, filterByPriority, filterByTags, filterByWatchtime, sortRows, toAnimeRows, toMediaRows, toPriorityBands, watchlistSummary, watchtimeBucket, WATCHTIME_CUTS, watchtimeDisplay, type WatchtimeKey } from '#lib/utils/watchlistStats.ts';
import { entriesAddedLabel, listLines, watchtimeTint, WATCHTIME_FILTERS } from '#lib/utils/watchlist.ts';
import { DEFAULT_WATCHLIST_FILTER, type WatchlistFilterState } from '#lib/stores/watchlistFilter.ts';

const NO_STATUSES = new Map<string, never>();
const LANG = 'english' as const;
const H = 3600;

describe('filterByTags', () => {
	const items = [item({ tag_uuid: 'a' }), item({ tag_uuid: 'b' }), item({ tag_uuid: 'c' })];

	it('returns all when no tags selected', () => {
		expect(filterByTags(items, [])).toHaveLength(3);
	});

	it('returns the union of selected tags', () => {
		expect(filterByTags(items, ['a', 'c']).map((i) => i.tag_uuid).sort()).toEqual(['a', 'c']);
	});

	it('returns the complement in exclude mode, and all when nothing is selected', () => {
		expect(filterByTags(items, ['a', 'c'], 'exclude').map((i) => i.tag_uuid)).toEqual(['b']);
		expect(filterByTags(items, [], 'exclude')).toHaveLength(3);
	});
});

// Noon UTC, so the date reads the same in every zone the suite might run in.
const entry = (tag: string, priority: number, added_at = '2026-03-04T12:00:00Z') =>
	item({ tag_uuid: tag, tag_name: tag.toUpperCase(), tag_color: `#${tag.repeat(3)}`, priority, added_at });

describe('listLines', () => {
	it('names one entry with its priority and no count', () => {
		expect(listLines([entry('a', 2)], true)).toEqual([{ name: 'A', color: '#aaa', detail: ' · Medium priority' }]);
	});

	it("takes each list's best priority and counts its media, in the order first seen", () => {
		expect(listLines([entry('b', 3), entry('a', 3), entry('b', 1)], true)).toEqual([
			{ name: 'B', color: '#bbb', detail: ' · High priority (2)' },
			{ name: 'A', color: '#aaa', detail: ' · Low priority (1)' },
		]);
	});

	it('leaves the priority out for a surface that already shows it', () => {
		expect(listLines([entry('a', 1), entry('a', 2)], false)).toEqual([{ name: 'A', color: '#aaa', detail: ' (2)' }]);
	});
});

describe('entriesAddedLabel', () => {
	it('dates one entry by itself and several by their earliest', () => {
		expect(entriesAddedLabel([entry('a', 1)])).toBe('Added Mar 4, 2026');
		expect(entriesAddedLabel([entry('a', 1), entry('b', 1, '2026-01-12T12:00:00Z')])).toBe('First added Jan 12, 2026');
	});

	it("reads entries added on one of the viewer's days as one add", () => {
		// The day's two ends in the suite's own zone: one local day wherever it runs, and in any
		// zone but UTC two UTC days, so a UTC-day comparison fails there. Under UTC itself no
		// pair of times can tell the two apart.
		const [dawn, night] = [new Date(2026, 2, 4, 0, 30), new Date(2026, 2, 4, 23, 30)].map((d) => d.toISOString());
		expect(entriesAddedLabel([entry('a', 1, dawn), entry('b', 1, night)])).toBe('Added Mar 4, 2026');
	});
});

describe('filterByPriority', () => {
	const rows = toMediaRows([item({ priority: 1 }), item({ priority: 2 }), item({ priority: 3 })], LANG);

	it('returns all when no priorities selected', () => {
		expect(filterByPriority(rows, [])).toHaveLength(3);
	});

	it('returns the union of selected priority bands', () => {
		expect(filterByPriority(rows, [1, 3]).map((r) => r.priority).sort()).toEqual([1, 3]);
	});
});

describe('toMediaRows', () => {
	it('makes one row per entry with a single tag color', () => {
		const rows = toMediaRows([item({ media_title: 'X', tag_color: '#111', anime_title: 'Anime' })], LANG);
		expect(rows).toHaveLength(1);
		expect(rows[0].title).toBe('X');
		expect(rows[0].subtitle).toBe('Anime');
		expect(rows[0].mainSide).toBeNull(); // main/side is an anime-grain concept
		expect(rows[0].colors).toEqual(['#111']);
		expect(rows[0].spoilerMediaUuid).not.toBeNull();
		// `key` is the ENTRY uuid at this grain, so the detail link and the scroll-back
		// anchor need the media uuid stated separately.
		expect(rows[0].detailUuid).toBe(rows[0].spoilerMediaUuid);
		expect(rows[0].detailUuid).not.toBe(rows[0].key);
	});

	it('flags note presence per media (noteCount 0/1)', () => {
		const rows = toMediaRows([item({ note: 'watch dubbed' }), item({ note: null })], LANG);
		expect(rows[0].note).toBe('watch dubbed');
		expect(rows[0].noteCount).toBe(1);
		expect(rows[1].noteCount).toBe(0);
	});
});

describe('toAnimeRows', () => {
	const items = [
		item({ anime_uuid: 'a1', anime_title: 'One', priority: 3, tag_uuid: 't1', tag_color: '#111', relation_type: 'main' }),
		item({ anime_uuid: 'a1', anime_title: 'One', priority: 1, tag_uuid: 't2', tag_color: '#222', relation_type: 'side_story' }),
		item({ anime_uuid: 'a2', anime_title: 'Two', priority: 2, tag_uuid: 't1', tag_color: '#111' }),
	];

	it('aggregates media into one row per anime with a main/side breakdown', () => {
		const rows = toAnimeRows(items, LANG, NO_STATUSES);
		expect(rows).toHaveLength(2);
		const a1 = rows.find((r) => r.key === 'a1')!;
		expect(a1.subtitle).toBeNull(); // anime grain uses mainSide, not subtitle
		expect(a1.mainSide).toBe('1 main · 1 side');
	});

	it("labels a row's adds over all of its entries", () => {
		const added = (dates: string[]) =>
			toAnimeRows(dates.map((added_at) => item({ anime_uuid: 'x', added_at })), LANG, NO_STATUSES)[0].added;
		expect(added(['2026-03-04T12:00:00Z', '2026-01-12T12:00:00Z'])).toBe('First added Jan 12, 2026');
		expect(added([new Date(2026, 2, 4, 0, 30), new Date(2026, 2, 4, 23, 30)].map((d) => d.toISOString()))).toBe('Added Mar 4, 2026');
	});

	it("counts how many of an anime's media carry a note and carries their texts", () => {
		const withNotes = [
			item({ anime_uuid: 'x', note: 'a' }),
			item({ anime_uuid: 'x', note: null }),
			item({ anime_uuid: 'x', note: 'b' }),
		];
		const x = toAnimeRows(withNotes, LANG, NO_STATUSES).find((r) => r.key === 'x')!;
		expect(x.noteCount).toBe(2);
		expect(x.note).toBeNull(); // the single-note field isn't used at anime grain
		expect(x.noteTexts).toEqual(['a', 'b']); // texts are carried for the tooltip
	});

	it('orders noteTexts chronologically (year, season, mal_id) like the media table', () => {
		const notes = [
			item({ anime_uuid: 'x', note: '2020', anime_season_name: null, anime_season_year: 2020, mal_id: 1 }),
			item({ anime_uuid: 'x', note: 'fall-2021', anime_season_name: 'Fall', anime_season_year: 2021, mal_id: 5 }),
			item({ anime_uuid: 'x', note: 'winter-2020', anime_season_name: 'Winter', anime_season_year: 2020, mal_id: 9 }),
			item({ anime_uuid: 'x', note: 'spring-2020', anime_season_name: 'Spring', anime_season_year: 2020, mal_id: 3 }),
		];
		const x = toAnimeRows(notes, LANG, NO_STATUSES).find((r) => r.key === 'x')!;
		expect(x.noteTexts).toEqual(['winter-2020', 'spring-2020', '2020', 'fall-2021']);
	});

	it('media grain leaves noteTexts empty (uses the note field instead)', () => {
		const rows = toMediaRows([item({ note: 'x' })], LANG);
		expect(rows[0].noteTexts).toEqual([]);
	});

	it('uses the most-urgent (min) priority and distinct tag colors (gradient source)', () => {
		const a1 = toAnimeRows(items, LANG, NO_STATUSES).find((r) => r.key === 'a1')!;
		expect(a1.priority).toBe(1);
		expect(a1.colors).toEqual(['#111', '#222']); // two distinct tags → gradient
		expect(a1.lists).toEqual([ // the dot's tooltip, a line per list in the colours' order
			{ name: 'A', color: '#111', detail: ' (1)' },
			{ name: 'A', color: '#222', detail: ' (1)' },
		]);
		expect(a1.spoilerMediaUuid).toBeNull(); // anime covers aren't spoiler-guarded
	});

	it('sums the runtimes of its entries', () => {
		const rows = toAnimeRows(
			[
				item({ anime_uuid: 'x', total_watch_time: 4 * H }),
				item({ anime_uuid: 'x', total_watch_time: 5 * H }),
			],
			LANG,
			NO_STATUSES,
		);
		expect(rows[0].watchSeconds).toBe(9 * H);
		expect(rows[0].watchPartial).toBe(false);
	});

	it('marks the sum partial when only some entries have a known runtime', () => {
		const rows = toAnimeRows(
			[
				item({ anime_uuid: 'x', total_watch_time: 4 * H }),
				item({ anime_uuid: 'x', total_watch_time: 4 * H }),
				item({ anime_uuid: 'x', total_watch_time: null }), // an unlisted-length movie
			],
			LANG,
			NO_STATUSES,
		);
		// A lower bound, not a total — the card renders it as "8h+".
		expect(rows[0].watchSeconds).toBe(8 * H);
		expect(rows[0].watchPartial).toBe(true);
	});

	it('has no runtime at all when every entry is unknown', () => {
		const rows = toAnimeRows(
			[item({ anime_uuid: 'x', total_watch_time: null }), item({ anime_uuid: 'x', total_watch_time: null })],
			LANG,
			NO_STATUSES,
		);
		// Null, not 0 — nothing is known, so there is no lower bound to advertise either.
		expect(rows[0].watchSeconds).toBeNull();
		expect(rows[0].watchPartial).toBe(false);
	});
});

describe('watchtimeBucket', () => {
	it.each([
		[1, 'short'],
		[5 * H - 1, 'short'],
		[5 * H, 'medium'],
		[10 * H - 1, 'medium'],
		[10 * H, 'medium'],
		[10 * H + 1, 'long'],
		[30 * H, 'long'],
	])('buckets %i seconds as %s', (seconds, expected) => {
		expect(watchtimeBucket(seconds)).toBe(expected);
	});

	it('gives an unknown runtime no bucket at all', () => {
		// Not a fourth band and emphatically not "short": an open-ended show has no episode
		// count, so any band would be a guess.
		expect(watchtimeBucket(null)).toBeNull();
		expect(watchtimeBucket(0)).toBeNull();
	});
});

describe('WATCHTIME_FILTERS tints', () => {
	it('renders every band from one teal shade on both surfaces', () => {
		// The fill and the text are two literals — Tailwind scans source, so neither can be
		// composed from a shared shade — which leaves them free to drift a step apart and
		// look like a rendering bug rather than a typo. Sitting on one line is not a guard;
		// this is.
		for (const f of WATCHTIME_FILTERS) {
			expect(f.fill, `${f.key} fill`).toMatch(/^bg-[a-z]+-\d+\b/);
			expect(f.text, `${f.key} text`).toMatch(/^text-[a-z]+-\d+$/);
			expect(f.text.match(/\d+/)![0], `${f.key} shade`).toBe(f.fill.match(/\d+/)![0]);
		}
	});

	it('states the same thresholds in its labels that the buckets use', () => {
		// The labels are prose ("< 5h"), the cuts are seconds — one number spelled two ways,
		// so a moved threshold has to move both or the chip lies about what it selects.
		const h = (k: 'short' | 'medium') => WATCHTIME_CUTS[k] / 3600;
		expect(WATCHTIME_FILTERS.map((f) => f.label)).toEqual([`< ${h('short')}h`, `${h('short')}\u2013${h('medium')}h`, `> ${h('medium')}h`]);
	});

	it('gives the three bands three distinct shades', () => {
		const shades = WATCHTIME_FILTERS.map((f) => f.text.match(/\d+/)![0]);
		expect(new Set(shades).size).toBe(WATCHTIME_FILTERS.length);
	});
});

describe('watchtimeDisplay', () => {
	it('labels a known runtime, a lower bound, and an unknown one', () => {
		expect(watchtimeDisplay(8 * H, false).label).toBe('8h');
		expect(watchtimeDisplay(8 * H, true).label).toBe('8h+');
		expect(watchtimeDisplay(null, false).label).toBe('N/A');
	});

	it('explains only the readings a bare number cannot carry', () => {
		// Each hint mounts a Tooltip, and each Tooltip its own Provider, so a plain duration
		// has to come back with nothing to say.
		expect(watchtimeDisplay(8 * H, false).hint).toBeNull();
		expect(watchtimeDisplay(8 * H, true).hint).not.toBeNull();
		expect(watchtimeDisplay(null, false).hint).not.toBeNull();
	});

	it('keeps an unknown runtime off the band ramp entirely', () => {
		// Both surfaces fall back to neutral, or absence of data would read as a size.
		for (const surface of ['fill', 'text'] as const) {
			expect(watchtimeDisplay(null, false)[surface]).toBe(watchtimeTint(null)[surface]);
			expect(watchtimeTint(null)[surface]).not.toBe(watchtimeTint('short')[surface]);
		}
	});
});

describe('filterByWatchtime', () => {
	const rows = toMediaRows(
		[
			item({ media_title: 'Short', total_watch_time: 2 * H }),
			item({ media_title: 'Medium', total_watch_time: 7 * H }),
			item({ media_title: 'Long', total_watch_time: 20 * H }),
			item({ media_title: 'Unknown', total_watch_time: null }),
		],
		LANG,
	);

	it('returns all when no band is selected', () => {
		expect(filterByWatchtime(rows, [])).toHaveLength(4);
	});

	it('returns the union of selected bands', () => {
		expect(filterByWatchtime(rows, ['short', 'long']).map((r) => r.title).sort()).toEqual(['Long', 'Short']);
	});

	it('drops an unknown runtime under every selection', () => {
		for (const selected of [['short'], ['medium'], ['long']] as WatchtimeKey[][]) {
			expect(filterByWatchtime(rows, selected).map((r) => r.title)).not.toContain('Unknown');
		}
	});
});

describe('toPriorityBands', () => {
	const rows = toMediaRows(
		[
			item({ priority: 1, media_title: 'Zeta' }),
			item({ priority: 3, media_title: 'Alpha' }),
			item({ priority: 1, media_title: 'Alpha' }),
		],
		LANG,
	);

	it('drops empty bands and orders within a band by title', () => {
		const bands = toPriorityBands(rows, 'desc');
		expect(bands.map((b) => b.priority)).toEqual([1, 3]);
		expect(bands[0].rows.map((r) => r.title)).toEqual(['Alpha', 'Zeta']);
	});

	it('desc puts High first; asc flips it', () => {
		expect(toPriorityBands(rows, 'asc').map((b) => b.priority)).toEqual([3, 1]);
	});
});

describe('sortRows', () => {
	const rows = toMediaRows(
		[
			item({ media_title: 'B', priority: 1, added_at: '2024-03-01T00:00:00Z' }),
			item({ media_title: 'A', priority: 3, added_at: '2024-01-01T00:00:00Z' }),
		],
		LANG,
	);

	it('sorts by title, priority, and date', () => {
		expect(sortRows(rows, 'title', 'asc').map((r) => r.title)).toEqual(['A', 'B']);
		expect(sortRows(rows, 'priority', 'asc').map((r) => r.priority)).toEqual([1, 3]);
		expect(sortRows(rows, 'date', 'desc').map((r) => r.addedAt)).toEqual([
			'2024-03-01T00:00:00Z',
			'2024-01-01T00:00:00Z',
		]);
	});

	it('sorts by note count (desc = most-noted first)', () => {
		const noteRows = toAnimeRows(
			[
				item({ anime_uuid: 'x', anime_title: 'X', note: 'a' }),
				item({ anime_uuid: 'x', anime_title: 'X', note: 'b' }),
				item({ anime_uuid: 'y', anime_title: 'Y', note: 'a' }),
				item({ anime_uuid: 'z', anime_title: 'Z', note: null }),
			],
			LANG,
			NO_STATUSES,
		);
		expect(sortRows(noteRows, 'note', 'desc').map((r) => r.noteCount)).toEqual([2, 1, 0]);
	});

	it('sorts by runtime, with an unknown one last in BOTH directions', () => {
		const timed = toMediaRows(
			[
				item({ media_title: 'B', total_watch_time: 8 * H }),
				item({ media_title: 'A', total_watch_time: 2 * H }),
				item({ media_title: 'U', total_watch_time: null }),
			],
			LANG,
		);
		expect(sortRows(timed, 'time', 'asc').map((r) => r.title)).toEqual(['A', 'B', 'U']);
		// Unknown is missing data, not a long show — flipping the direction must not lift it.
		expect(sortRows(timed, 'time', 'desc').map((r) => r.title)).toEqual(['B', 'A', 'U']);
	});

	it('breaks an exact runtime tie with the partial flag', () => {
		// `8h+` is strictly more than `8h`, so it sorts after on ascending. Named so the title
		// tiebreak points the other way: without the partial flag the ascending pass would
		// read ['Alpha', 'Zulu'], so this assertion genuinely separates the two.
		const rows = toAnimeRows(
			[
				item({ anime_uuid: 'p', anime_title: 'Alpha', total_watch_time: 8 * H }),
				item({ anime_uuid: 'p', anime_title: 'Alpha', total_watch_time: null }),
				item({ anime_uuid: 'e', anime_title: 'Zulu', total_watch_time: 8 * H }),
			],
			LANG,
			NO_STATUSES,
		);
		expect(sortRows(rows, 'time', 'asc').map((r) => r.title)).toEqual(['Zulu', 'Alpha']);
		expect(sortRows(rows, 'time', 'desc').map((r) => r.title)).toEqual(['Alpha', 'Zulu']);
	});

	it('keeps ties in a stable (title-ascending) order when the direction flips', () => {
		const tied = toMediaRows(
			[item({ media_title: 'Beta', priority: 2 }), item({ media_title: 'Alpha', priority: 2 })],
			LANG,
		);
		// Same priority → title-ascending both ways (Alpha before Beta), not reversed by dir.
		expect(sortRows(tied, 'priority', 'asc').map((r) => r.title)).toEqual(['Alpha', 'Beta']);
		expect(sortRows(tied, 'priority', 'desc').map((r) => r.title)).toEqual(['Alpha', 'Beta']);
	});
});

describe('buildWatchlistView', () => {
	// The ORDER of the pipeline, which is the only reason it is a function rather than a
	// `$derived` chain in WatchlistListTab. Each of these fails on a reordering that every
	// other suite in this file would pass.
	const view = (items: ReturnType<typeof item>[], f: Partial<WatchlistFilterState> = {}) =>
		buildWatchlistView(items, { ...DEFAULT_WATCHLIST_FILTER, ...f }, LANG, NOW);

	// One anime across two lists: a long main entry, and a short side story whose own list
	// cannot support the standalone exemption. The franchise is airing.
	const split = [
		item({
			anime_uuid: 'x',
			tag_uuid: 'main',
			franchise_airing: true,
			total_watch_time: 60 * H,
			priority: 1,
		}),
		item({
			anime_uuid: 'x',
			tag_uuid: 'extras',
			franchise_airing: true,
			relation_type: 'side_story',
			total_watch_time: 30 * 60,
			priority: 3,
		}),
	];
	const verdict = (f: Partial<WatchlistFilterState>) => view(split, f).rows[0]?.readyStatus;

	it('scopes the verdict to the selected lists', () => {
		// Fails if `statusByAnime` is fed the raw items instead of the tag-filtered ones.
		// Also the standalone half of readiness.md's scoping table, and the symptom that
		// prompted it: the side story's list cannot borrow the long entry's exemption, so
		// the badge stops contradicting the runtime rendered beside it.
		expect(verdict({ tagUuids: ['main'] })).toBe('standalone');
		expect(verdict({ tagUuids: ['extras'] })).toBe('hot');
		expect(verdict({})).toBe('standalone'); // no selection = the whole watchlist
		// Excluding one list scopes exactly like including the other; fails if the pipeline
		// drops `tagMode`.
		expect(verdict({ tagUuids: ['extras'], tagMode: 'exclude' })).toBe('standalone');
		expect(verdict({ tagUuids: ['main'], tagMode: 'exclude' })).toBe('hot');
	});

	it('does not let the priority or watchtime chips move a verdict', () => {
		// Both are ROW filters, applied after the badge is stamped, so the aggregate row
		// carries the most urgent priority and the summed runtime — neither chip below
		// matches it, and a row filter can only drop a row, never re-judge it.
		//
		// The two empty expectations are the guard: hoisting either filter above
		// `toAnimeRows` would leave the 30-minute priority-3 side story judging the anime
		// alone, and each would then yield one Hot row instead of none.
		expect(verdict({ priorities: [1] })).toBe('standalone');
		expect(view(split, { priorities: [3] }).rows).toHaveLength(0);
		expect(view(split, { watchtime: ['short'] }).rows).toHaveLength(0);
	});

	it('sums an anime row over the selected lists, matching the badge beside it', () => {
		// The asymmetry that started this: the runtime followed the Lists chips while the
		// verdict did not, so a card could read "30m" next to a Standalone badge.
		expect(view(split, { tagUuids: ['extras'] }).rows[0].watchSeconds).toBe(30 * 60);
		expect(view(split, { tagUuids: ['main'] }).rows[0].watchSeconds).toBe(60 * H);
	});

	it('sorts only the table copy, leaving the grid rows for the priority bands', () => {
		const rows = [item({ anime_uuid: 'b', media_title: 'Beta' }), item({ anime_uuid: 'a', media_title: 'Alpha' })];
		const built = view(rows, { grain: 'media', sort: 'title', sortDir: 'asc' });
		expect(built.tableRows.map((r) => r.title)).toEqual(['Alpha', 'Beta']);
		expect(built.rows.map((r) => r.title)).toEqual(['Beta', 'Alpha']);
	});
});

describe('watchlistSummary', () => {
	const items = [
		item({ media_uuid: 'm1', anime_uuid: 'A', genres: ['Action'], studios: ['X'], original_source: 'Manga' }),
		item({ media_uuid: 'm2', anime_uuid: 'A', genres: ['Action', 'Drama'], studios: ['X'], original_source: 'Manga' }),
		item({ media_uuid: 'm3', anime_uuid: 'B', genres: ['Comedy'], studios: ['Y'] }),
	];
	const rated = [
		{ media_uuid: 'm1', anime_uuid: 'A' }, // on watchlist AND rated
		{ media_uuid: 'm9', anime_uuid: 'A' }, // NOT on watchlist, but rated under A
		{ media_uuid: 'm3', anime_uuid: 'B' }, // on watchlist AND rated
	];

	it('counts totals, already-rated, and continuations', () => {
		const s = watchlistSummary(items, rated);
		expect(s.totalMedia).toBe(3);
		expect(s.totalAnime).toBe(2);
		expect(s.alreadyRated).toBe(2); // m1, m3
		// Only m2: unrated, and anime A has another rated media (m1/m9). m1 + m3 are themselves
		// rated → rewatches, not continuations. m3's anime B has no OTHER rated media anyway.
		expect(s.continuations).toBe(1);
	});

	it('counts genres/sources/studios per distinct anime (a franchise counted once), ties by name', () => {
		const s = watchlistSummary(items, rated);
		// Action appears on m1 + m2 but both are anime A → count 1 (anime), main=2 media.
		expect(s.topGenres.find((g) => g.name === 'Action')).toEqual({ name: 'Action', count: 1, main: 2, side: 0, seconds: 0 });
		expect(s.topGenres.map((g) => g.name)).toEqual(['Action', 'Comedy', 'Drama']);
		expect(s.topStudios.map((g) => g.name)).toEqual(['X', 'Y']);
		// A scalar source counts like a one-tag list; m3 has none and is skipped.
		expect(s.topSources).toEqual([{ name: 'Manga', count: 1, main: 2, side: 0, seconds: 0 }]);
	});

	it('sums queued runtime (total_watch_time) overall and per tag', () => {
		const s = watchlistSummary(
			[
				item({ media_uuid: 'a', anime_uuid: 'A', genres: ['Action'], total_watch_time: 17280 }),
				item({ media_uuid: 'b', anime_uuid: 'B', genres: ['Action'], total_watch_time: 7200 }),
				item({ media_uuid: 'c', anime_uuid: 'C', genres: ['Comedy'], total_watch_time: null }), // unknown → 0
			],
			[],
		);
		expect(s.totalQueuedSeconds).toBe(17280 + 7200);
		expect(s.topGenres.find((g) => g.name === 'Action')?.seconds).toBe(17280 + 7200);
		expect(s.topGenres.find((g) => g.name === 'Comedy')?.seconds).toBe(0);
	});

	it('respects the top-N limits', () => {
		const many = ['g1', 'g2', 'g3', 'g4', 'g5', 'g6'].map((g, i) =>
			item({ media_uuid: `x${i}`, anime_uuid: `AN${i}`, genres: [g], studios: [`s${i}`] }),
		);
		const s = watchlistSummary(many, []);
		expect(s.topGenres).toHaveLength(5);
		expect(s.topStudios).toHaveLength(5);
		expect(s.alreadyRated).toBe(0);
		expect(s.continuations).toBe(0);
	});
});
