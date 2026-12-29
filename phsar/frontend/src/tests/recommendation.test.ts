/**
 * A ranked tile's dot, header, row order and words (`utils/recommendation.ts`).
 */
import { describe, it, expect } from 'vitest';
import type { Recommendation, RecommendationLine } from '#lib/types/api.ts';
import {
	FAMILY_COLOUR,
	dotBackground,
	formatMultiplier,
	header,
	hotBadges,
	reasonRows,
	wedges,
} from '#lib/utils/recommendation.ts';
import { recommendation } from './fixtures/recommendation.ts';

const L = {
	watchlist: { concept: 'watchlist', family: 'list', multiplier: 3.87, timing: null, priority: 3, list_name: 'Isekai', listed_ago: 10 },
	finale: { concept: 'finale', family: 'timing', multiplier: 2.59, timing: null, days: 76 },
	genre: { concept: 'genre', family: 'taste', multiplier: 2.23, timing: null, genres: ['Reincarnation', 'Isekai'] },
	galaxy: { concept: 'galaxy', family: 'taste', multiplier: 1.95, timing: null, sector: 'Fantasy', region: 'Reborn' },
	length: { concept: 'length', family: 'length', multiplier: 1.42, timing: null, hours: 4.73 },
	mal: { concept: 'mal', family: 'quality', multiplier: 0.53, timing: null, top_percent: 20 },
} satisfies Record<string, RecommendationLine>;

const rec = (lines: RecommendationLine[], over: Partial<Recommendation> = {}) => recommendation({ lines, ...over });

// Stored strongest first, as the backend sends them.
const tile = rec([L.watchlist, L.finale, L.genre, L.galaxy, L.mal, L.length]);

describe('the dot', () => {
	it('sizes each family by its lines’ lift, dropping a share under the floor', () => {
		const pie = wedges(tile);
		// Taste's two lines outweigh the list's one; length's 8% drops out and the rest fill the dot.
		expect(pie.map((w) => w.family)).toEqual(['taste', 'list', 'timing']);
		expect(pie.reduce((sum, w) => sum + w.share, 0)).toBeCloseTo(1);
		expect(pie[0].share).toBeCloseTo(0.39, 2);
	});

	it('fills with one colour when one family dominates', () => {
		const strong = { ...L.watchlist, multiplier: 8 };
		expect(wedges(rec([strong, { ...L.genre, multiplier: 1.2 }]))).toEqual([{ family: 'list', share: 1 }]);
	});

	it('draws the pie clockwise from 12, and one colour for every other verdict', () => {
		expect(dotBackground(tile)).toMatch(new RegExp(`^conic-gradient\\(${FAMILY_COLOUR.taste} 0\\.00% `));
		const grey = dotBackground(rec(tile.lines, { verdict: 'ranked' }));
		expect(dotBackground(rec(tile.lines, { held: true }))).toBe(grey);
		expect(dotBackground(rec(tile.lines, { verdict: 'not_recommended' }))).not.toBe(grey);
	});
});

describe('the hot badges', () => {
	it('name why a tile reads hot, in the order the backend lists it', () => {
		expect(hotBadges(rec([]))).toEqual([]);
		expect(hotBadges(rec([], { hot: ['soon'] })).map((b) => b.label)).toEqual(['Due next season']);
		expect(hotBadges(rec([], { hot: ['airing', 'soon'] })).map((b) => b.label)).toEqual(['Airing', 'Due next season']);
	});
});

describe('the tooltip', () => {
	it('says the verdict, and the hot note over it', () => {
		expect(header(tile)).toBe('Recommended because');
		expect(header(rec([], { verdict: 'ranked' }))).toBe('Ranked by');
		expect(header(rec([], { verdict: 'not_recommended' }))).toBe('Not recommended because');
		expect(header(rec([], { held: true }))).toBe('Hot: ranked after the rest, as your settings ask');
	});

	it('orders a recommended tile’s rows as its pie, then what pulls it down', () => {
		const rows = reasonRows(tile);
		expect(rows.map((r) => r.label)).toEqual(['Genre', 'Galaxy', 'Watchlist', 'Finale', 'Length', 'MAL']);
		expect(rows.at(-1)).toMatchObject({ tone: 'down', multiplier: '×0.53' });
	});

	it('leads a not-recommended tile with what pulls it down, and a ranked one strongest first', () => {
		expect(reasonRows(rec(tile.lines, { verdict: 'not_recommended' }))[0].label).toBe('MAL');
		expect(reasonRows(rec(tile.lines, { verdict: 'ranked' })).map((r) => r.label)).toEqual(['Watchlist', 'Finale', 'Genre', 'Galaxy', 'MAL', 'Length']);
	});
});

describe('a line’s words', () => {
	const pieces = (line: RecommendationLine) => reasonRows(rec([line], { verdict: 'ranked' }))[0];
	// As read: the pieces on one line, without the joiners that keep a range whole.
	const read = (parts?: string[]) => parts?.join(' ').replaceAll('\u2060', '');
	const row = (line: RecommendationLine) => {
		const { label, text, timing, multiplier } = pieces(line);
		return { label, text: read(text), timing: read(timing?.text), multiplier };
	};

	it('breaks a long line between its parts: a galaxy’s region, a count, never inside a span of years', () => {
		expect(pieces(L.galaxy).text).toEqual(['Fantasy ›', 'Reborn']);
		const release = { concept: 'release', family: 'timing', multiplier: 1.3, year: 2026, timing: { facet: 'release', multiplier: 1.3, ago: 1, in_import: false, first_year: 2023, last_year: 2026 } } as const;
		expect(pieces(release).timing?.text).toEqual(['last 2023\u2060–\u20602026 pick', '1 anime ago']);
	});

	it('names a watchlist entry, or its absence, with its list’s clock', () => {
		const timed = { ...L.watchlist, timing: { facet: 'list', multiplier: 1.3, ago: null, in_import: false } } as const;
		expect(row(timed)).toMatchObject({ text: 'low · Isekai · listed 10 anime ago', timing: 'no pick from Isekai yet' });
		expect(row({ ...L.watchlist, priority: 0, list_name: null, listed_ago: null, multiplier: 0.15 })).toMatchObject({ text: 'not on your watchlist', multiplier: '×0.15' });
	});

	it('words a new franchise by the habit its multiplier measures', () => {
		const fresh = { concept: 'continuation', family: 'taste', timing: null, continues: false } as const;
		expect(row({ ...fresh, multiplier: 0.62 }).text).toBe("you mostly go on with ones you've started");
		expect(row({ ...fresh, multiplier: 1.4 }).text).toBe('you often start something new');
		expect(row({ ...fresh, continues: true, last_watched_ago: 1, multiplier: 2.4 })).toMatchObject({ label: 'Continues', text: 'last watched 1 anime ago' });
	});

	it('dates a finale in days, then months, then years', () => {
		const finale = (days: number) => row({ ...L.finale, days }).text;
		// Years start at two completed ones: 730 days is 1.999 years, 1000 is 2.7.
		expect([finale(-5), finale(76), finale(730), finale(1000)]).toEqual(['ends in 5 days', 'ended 3 months ago', 'ended 24 months ago', 'ended 2 years ago']);
	});

	it('quotes a favourite’s title, one piece with its “near”', () => {
		const favourite = { concept: 'favourite', family: 'taste', multiplier: 1.3, timing: null, anime: 'a1', title: 'How a Realist Hero Rebuilt the Kingdom' } as const;
		expect(pieces(favourite).text).toEqual(['near “How a Realist Hero Rebuilt the Kingdom”']);
	});

	it('calls a finale’s clock fresh within a year and old past it', () => {
		const timing = { facet: 'finale_fresh', multiplier: 1.3, ago: null, in_import: false } as const;
		expect(row({ ...L.finale, timing }).timing).toBe('no show this fresh yet');
		expect(row({ ...L.finale, days: 4000, timing }).timing).toBe('no show this old yet');
	});

	it('says what each timing counts, and when', () => {
		const mal: RecommendationLine = { ...L.mal, timing: { facet: 'mal', multiplier: 0.7, ago: 27, in_import: false, band: [10, 20] } };
		expect(row(mal)).toMatchObject({ text: 'Top 20%', timing: 'last Top 10–20% pick 27 anime ago' });
		// The row and its timing each carry their part, multiplying to the whole ×0.53.
		expect(pieces(mal)).toMatchObject({ multiplier: '×0.76', tone: 'down', timing: { multiplier: '×0.70', tone: 'down' } });
		// A row lifted by its timing alone reads ×1.0, in neither colour.
		expect(pieces({ ...mal, multiplier: 1.3, timing: { ...mal.timing!, multiplier: 1.3 } })).toMatchObject({ multiplier: '×1.0', tone: 'flat', timing: { tone: 'up' } });
		const release = { concept: 'release', family: 'timing', multiplier: 1.48, year: 2023, timing: { facet: 'release', multiplier: 1.3, ago: null, in_import: true, first_year: 2022, last_year: 2026 } } as const;
		expect(row(release).timing).toBe('last 2022–2026 pick before your history start');
		const genre: RecommendationLine = { ...L.genre, timing: { facet: 'genre', multiplier: 1.3, ago: 3, in_import: false, genre: 'Harem' } };
		expect(row(genre).timing).toBe('last Harem pick 3 anime ago');
		const start = { concept: 'continuation', family: 'taste', multiplier: 1.3, continues: false, timing: { facet: 'continuation', multiplier: 1.3, ago: null, in_import: false, continuation: false } } as const;
		expect(row(start).timing).toBe('no new start yet');
	});

	it('reads the binge rate beside its multiplier', () => {
		expect(row({ concept: 'next_part', family: 'timing', multiplier: 315, timing: null, rate: 0.7 })).toMatchObject({
			text: 'you go straight on 70% of the time',
			multiplier: '×320',
		});
	});

	it('rounds a multiplier to two significant digits', () => {
		expect([8.246, 37.3, 1.9537, 0.149, 315].map(formatMultiplier)).toEqual(['×8.2', '×37', '×2.0', '×0.15', '×320']);
	});
});
