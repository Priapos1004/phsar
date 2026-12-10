/**
 * The nightly refresh's audit as the admin reads it: the logic in `utils/recommenderAudit.ts`, the
 * part of the card and the job page a test reaches without a DOM.
 */
import { describe, it, expect } from 'vitest';
import type { RecommenderDriftGroup, RecommenderDriftStat, RecommenderNight } from '#lib/types/api.ts';
import { driftCell, driftOption, gapClass } from '#lib/utils/recommenderAudit.ts';
import { TONE_CLASS } from '#lib/utils/recommendation.ts';

const group = (users: number, turnover: RecommenderDriftStat | null, rbo: RecommenderDriftStat | null = null): RecommenderDriftGroup => ({
	users,
	turnover,
	verdict_changes: null,
	rbo,
});
const night = (at: string, quiet: RecommenderDriftGroup, active: RecommenderDriftGroup): RecommenderNight => ({
	job_uuid: at,
	finished_at: at,
	drift: { unknown: 2, quiet, active },
});

const trend = [
	night('2026-12-01T03:00:00Z', group(2, { median: 1, worst: 3 }, { median: 0.9, worst: 0.8 }), group(0, null)),
	night('2026-12-02T03:00:00Z', group(1, { median: 2, worst: 2 }), group(1, { median: 5, worst: 7 })),
];

type Line = { name: string; data: (number | null)[]; lineStyle: { type: string; color: string } };

describe('driftOption', () => {
	it("draws each group's median solid and its worst dashed in its colour, a night without the group as a gap", () => {
		const series = driftOption(trend, 'turnover', ['a', 'b']).series as Line[];
		expect(series.map((s) => [s.name, s.lineStyle.type, s.lineStyle.color, s.data])).toEqual([
			['Quiet median', 'solid', 'a', [1, 2]],
			['Quiet worst', 'dashed', 'a', [3, 2]],
			['Active median', 'solid', 'b', [null, 5]],
			['Active worst', 'dashed', 'b', [null, 7]],
		]);
	});

	it('reads the overlap on an axis that ends at 1', () => {
		const option = driftOption(trend, 'rbo', ['a', 'b']);
		expect((option.series as Line[])[1]).toMatchObject({ name: 'Quiet worst', data: [0.8, null] });
		expect(option.yAxis).toMatchObject({ min: 0, max: 1 });
	});

	it("tooltips the night's groups with their users, and the unknown", () => {
		const tooltip = driftOption(trend, 'turnover', ['a', 'b']).tooltip as { formatter: (p: unknown) => string };
		const lines = tooltip.formatter([{ dataIndex: 0 }]).split('<br>');
		expect(lines.slice(1)).toEqual(['Quiet (2 users): median 1 · worst 3', 'Active (0 users): none', 'Unknown: 2']);
	});
});

describe('gapClass', () => {
	it('colours pooled picks a clear step off the prior, bold past twice or half, and leaves the rest plain', () => {
		expect(gapClass(9.1, 6)).toBe(TONE_CLASS.up);
		expect(gapClass(8.4, 4.1)).toBe(`${TONE_CLASS.up} font-semibold`);
		expect(gapClass(2.1, 2)).toBe('');
		expect(gapClass(0.59, 0.82)).toBe('');
		expect(gapClass(0.31, 0.78)).toBe(`${TONE_CLASS.down} font-semibold`);
		expect(gapClass(null, 2)).toBe('');
	});
});

describe('driftCell', () => {
	it('reads median / worst, a count to one decimal and the overlap to two, a dash without users', () => {
		expect(driftCell(group(3, { median: 2.5, worst: 4 }), 'turnover')).toBe('2.5 / 4');
		expect(driftCell(group(3, null, { median: 0.876, worst: 0.5 }), 'rbo')).toBe('0.88 / 0.50');
		expect(driftCell(group(0, null), 'turnover')).toBe('—');
	});

	it('marks an overlap that only rounds to a bound with a tilde', () => {
		expect(driftCell(group(3, null, { median: 0.998, worst: 0.004 }), 'rbo')).toBe('~1.00 / ~0.00');
		expect(driftCell(group(3, null, { median: 1, worst: 0 }), 'rbo')).toBe('1.00 / 0.00');
	});
});
