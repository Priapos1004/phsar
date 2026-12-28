import { describe, it, expect } from 'vitest';
import { formatNumber, formatDuration, formatDurationCompact, formatDecimalDigits, clampAndSnapScore, roundScore, formatScore, formatScoreWithStep, escapeHtml, formatAirDate, formatPaddedAirDate, formatAiringStatus, airingStatusParts, airingTip, airingUntil, estimateFinale, describeFinale, formatSeason, resolveTitle } from '#lib/utils/formatString.ts';
import { expectNoDateParsedFromString } from './fixtures/dates.ts';

describe('formatSeason', () => {
	it.each([
		['Fall', 2026, 'Fall 2026'],
		[null, 2027, '2027'],
		[null, null, null],
	])('%s %s reads %s', (name, year, shown) => {
		expect(formatSeason(name, year)).toBe(shown);
	});
});

describe('formatNumber', () => {
	it('formats integers with commas', () => {
		expect(formatNumber(1234242)).toBe('1,234,242');
	});

	it('preserves decimals', () => {
		expect(formatNumber(1234.12)).toBe('1,234.12');
	});

	it('handles small numbers', () => {
		expect(formatNumber(42)).toBe('42');
	});

	it('handles zero', () => {
		expect(formatNumber(0)).toBe('0');
	});

	it('accepts string input', () => {
		expect(formatNumber('1234567')).toBe('1,234,567');
	});
});

describe('formatDuration', () => {
	it('formats seconds only', () => {
		expect(formatDuration(45)).toBe('45s');
	});

	it('formats minutes and seconds', () => {
		expect(formatDuration(125)).toBe('2m 5s');
	});

	it('formats hours, minutes, seconds', () => {
		expect(formatDuration(3661)).toBe('1h 1m 1s');
	});

	it('formats days', () => {
		expect(formatDuration(90000)).toBe('1d 1h');
	});

	it('returns 0s for zero', () => {
		expect(formatDuration(0)).toBe('0s');
	});

	it('returns 0s for negative', () => {
		expect(formatDuration(-5)).toBe('0s');
	});
});

describe('formatDurationCompact', () => {
	it('keeps the two most-significant contiguous units', () => {
		expect(formatDurationCompact(360000)).toBe('4d 4h'); // 4d 4h 0m 0s
	});
	it('takes a contiguous run — does NOT skip an interior zero unit', () => {
		// 1d 0h 1m 1s: formatDuration would render "1d 1m 1s" (skips 0h); compact stops at days.
		expect(formatDurationCompact(86461)).toBe('1d');
	});
	it('trims trailing zero units', () => {
		expect(formatDurationCompact(86400)).toBe('1d'); // not "1d 0h"
	});
	it('falls back to smaller units when no large ones', () => {
		expect(formatDurationCompact(125)).toBe('2m 5s');
		expect(formatDurationCompact(0)).toBe('0s');
	});
});

describe('formatDecimalDigits', () => {
	it('pads with trailing zeros', () => {
		expect(formatDecimalDigits(5, 2)).toBe('5.00');
	});

	it('rounds to specified digits', () => {
		expect(formatDecimalDigits(3.14159, 2)).toBe('3.14');
	});

	it('extends decimal places', () => {
		expect(formatDecimalDigits(7.8, 4)).toBe('7.8000');
	});
});

describe('clampAndSnapScore', () => {
	describe('step 0.5', () => {
		const step = 0.5;

		it('rounds down to nearest 0.5', () => {
			expect(clampAndSnapScore(6.6, step)).toBe(6.5);
		});

		it('rounds up to nearest 0.5', () => {
			expect(clampAndSnapScore(6.8, step)).toBe(7.0);
		});

		it('snaps 9.656 to 9.5', () => {
			expect(clampAndSnapScore(9.656, step)).toBe(9.5);
		});

		it('keeps exact 0.5 values unchanged', () => {
			expect(clampAndSnapScore(7.5, step)).toBe(7.5);
		});

		it('keeps exact integers unchanged', () => {
			expect(clampAndSnapScore(8.0, step)).toBe(8.0);
		});

		it('clamps values above 10 to 10', () => {
			expect(clampAndSnapScore(15, step)).toBe(10.0);
			expect(clampAndSnapScore(10.3, step)).toBe(10.0);
		});

		it('clamps negative values to 0', () => {
			expect(clampAndSnapScore(-1, step)).toBe(0.0);
			expect(clampAndSnapScore(-0.5, step)).toBe(0.0);
		});

		it('handles zero', () => {
			expect(clampAndSnapScore(0, step)).toBe(0.0);
		});

		it('propagates NaN', () => {
			expect(clampAndSnapScore(NaN, step)).toBeNaN();
		});

		it('snaps 0.1 to 0', () => {
			expect(clampAndSnapScore(0.1, step)).toBe(0.0);
		});

		it('snaps 0.3 to 0.5', () => {
			expect(clampAndSnapScore(0.3, step)).toBe(0.5);
		});

		it('snaps 9.9 to 10', () => {
			expect(clampAndSnapScore(9.9, step)).toBe(10.0);
		});
	});

	describe('step 1', () => {
		const step = 1;

		it('rounds to nearest integer', () => {
			expect(clampAndSnapScore(6.6, step)).toBe(7);
			expect(clampAndSnapScore(6.4, step)).toBe(6);
		});

		it('clamps above 10', () => {
			expect(clampAndSnapScore(12, step)).toBe(10);
		});

		it('clamps below 0', () => {
			expect(clampAndSnapScore(-3, step)).toBe(0);
		});
	});

	describe('step 0.25', () => {
		const step = 0.25;

		it('snaps to nearest quarter', () => {
			expect(clampAndSnapScore(6.6, step)).toBe(6.5);
			expect(clampAndSnapScore(6.13, step)).toBe(6.25);
			expect(clampAndSnapScore(6.9, step)).toBe(7.0);
		});
	});

	describe('sheds float-arithmetic noise', () => {
		// Math.round(5.35 / 0.01) * 0.01 === 5.3500000000000005 — the snap must round it
		// back to a clean 2-dp value so the noise never reaches a saved rating.
		it('snaps cleanly at step 0.01', () => {
			expect(clampAndSnapScore(5.35, 0.01)).toBe(5.35);
			expect(clampAndSnapScore(7.07, 0.01)).toBe(7.07);
		});
		it('snaps cleanly at step 0.1', () => {
			expect(clampAndSnapScore(5.3, 0.1)).toBe(5.3);
		});
	});
});

describe('roundScore / formatScore', () => {
	it('roundScore strips float noise to 2 dp', () => {
		expect(roundScore(5.3500000000000005)).toBe(5.35);
		expect(roundScore(7.890000000000001)).toBe(7.89);
		expect(roundScore(8.5)).toBe(8.5);
	});
	it('formatScore shows only the decimals that remain after de-noising', () => {
		expect(formatScore(5.3500000000000005)).toBe('5.35');
		expect(formatScore(8.5)).toBe('8.5');
		expect(formatScore(10)).toBe('10');
	});
});

describe('formatScoreWithStep', () => {
	it('does NOT round a fine value down to one decimal (the chart bug)', () => {
		// 4.25 at any step must never render "4.3".
		expect(formatScoreWithStep(4.25, 0.25)).toBe('4.25');
		expect(formatScoreWithStep(4.25, 0.5)).toBe('4.25');
	});
	it('floors precision to the step decimals (8 → "8.0" at 0.5-step)', () => {
		expect(formatScoreWithStep(8, 0.5)).toBe('8.0');
		expect(formatScoreWithStep(8, 0.25)).toBe('8.00');
		expect(formatScoreWithStep(8, 1)).toBe('8');
	});
	it('expands beyond the step when the value itself needs it', () => {
		// A finer legacy rating keeps its precision even at a coarse step.
		expect(formatScoreWithStep(7.75, 0.5)).toBe('7.75');
	});
	it('sheds float-arithmetic noise before measuring precision', () => {
		expect(formatScoreWithStep(7.890000000000001, 0.5)).toBe('7.89');
	});
});

describe('escapeHtml', () => {
	it('escapes all five HTML-significant characters (& first)', () => {
		expect(escapeHtml(`<img src="x" onerror='alert(1)'> & done`)).toBe(
			'&lt;img src=&quot;x&quot; onerror=&#39;alert(1)&#39;&gt; &amp; done',
		);
	});

	it('leaves plain text untouched', () => {
		expect(escapeHtml('Fullmetal Alchemist: Brotherhood')).toBe('Fullmetal Alchemist: Brotherhood');
	});
});

describe('formatPaddedAirDate', () => {
	const now = new Date('2026-06-01T00:00:00Z');

	it.each([
		['2026-09-21', 'Sep 21'],
		['2019-06-29', 'Jun 29, 2019'],
		['2019-03-01', 'Mar 2019'],
		['2026-03-01', 'Mar 2026'],
		['2011-01-01', 'Jan 2011'],
		['2011-13-01', '2011-13-01'],
	])('shows %s at no more precision than MAL may have: %s', (ymd, shown) => {
		expect(formatPaddedAirDate(ymd, now)).toBe(shown);
	});

	it('never parses a string through Date on a 1st either', () => {
		expectNoDateParsedFromString(() => formatPaddedAirDate('2019-03-01', now));
	});
});

describe('formatAirDate', () => {
	it('never parses a string through Date, so no viewer timezone can shift it', () => {
		const now = new Date('2026-06-01T00:00:00Z');
		expectNoDateParsedFromString(() => expect(formatAirDate('2026-09-21', now)).toBe('Sep 21'));
	});

	it('keeps the day of a 1st: an airing end date may still move', () => {
		expect(formatAirDate('2027-01-01', new Date('2026-06-01T00:00:00Z'))).toBe('Jan 1, 2027');
	});

	it('drops the year when it is the current one, keeps it otherwise', () => {
		const now = new Date('2026-06-01T00:00:00Z');
		expect(formatAirDate('2026-09-21', now)).toBe('Sep 21');
		expect(formatAirDate('2027-03-15', now)).toBe('Mar 15, 2027');
	});

	it('returns the raw value rather than throwing on a shape it cannot read', () => {
		expect(formatAirDate('not-a-date')).toBe('not-a-date');
		expect(formatAirDate('2026-13-01')).toBe('2026-13-01');
	});
});

describe('formatAiringStatus', () => {
	it('joins the status and its qualifier', () => {
		expect(formatAiringStatus('Currently Airing', false)).toBe('Currently Airing');
		expect(formatAiringStatus('Currently Airing', true)).toBe('Currently Airing + upcoming content');
		expect(formatAiringStatus('Finished Airing', true)).toBe('upcoming content');
		expect(formatAiringStatus('Finished Airing', false)).toBe('Finished Airing');
		expect(formatAiringStatus('Not yet aired', true)).toBe('Not yet aired');
	});
});

/** A media, airing unless told otherwise, with its end as MAL gives it: a date, a year alone or nothing. */
const media = (end: string | number | null, relation_type = 'main', airing_status = 'Currently Airing') => ({
	media_type: 'TV', episodes: 12, aired_from: null, airing_status, relation_type,
	aired_to: typeof end === 'string' ? end : null,
	aired_to_year: typeof end === 'number' ? end : null,
});
const tv = { ...media(null), aired_from: '2026-10-02' };

describe('airingStatusParts', () => {
	// What only the parts form can show is that the qualifier is separable at all, which is
	// what lets the badge move it without breaking the phrase.
	it('keeps the qualifier separable from the status it qualifies', () => {
		// A fixed clock: an "until" passed or in another year reads differently.
		expect(airingStatusParts('Currently Airing', true, '2026-09-19', new Date(2026, 5, 1))).toEqual({
			main: 'Currently Airing until Sep 19',
			upcoming: '+ upcoming content',
			tone: 'airing',
		});
		// "upcoming content" is the whole phrase here, not a qualifier on a status,
		// so there is nothing to split and it must stay on the first line.
		expect(airingStatusParts('Finished Airing', true)).toEqual({
			main: 'upcoming content',
			upcoming: null,
			tone: 'upcoming',
		});
	});

	it('shows a passed "until" at no more precision than MAL may have padded it to', () => {
		const now = new Date(2026, 11, 22);
		expect(airingStatusParts('Currently Airing', false, '2026-12-01', now).main).toBe('Currently Airing until Dec 2026');
		expect(airingStatusParts('Currently Airing', false, '2027-01-01', now).main).toBe('Currently Airing until Jan 1, 2027');
		expect(airingStatusParts('Currently Airing', false, '2027', now).main).toBe('Currently Airing until 2027');
	});

	it('shows no date for finished or unaired titles even when one is passed', () => {
		expect(airingStatusParts('Finished Airing', false, '2011-01-01')).toMatchObject({ main: 'Finished Airing', tone: 'finished' });
		expect(airingStatusParts('Not yet aired', true, '2027-01-01')).toMatchObject({ main: 'Not yet aired', tone: 'unaired' });
	});
});

describe('resolveTitle', () => {
	// Mirrors the backend's `_NAMED` in test_search_ranking.py, so `resolveTitle` and its
	// SQL twin are tested on the same rows.
	const named: [string, string | null, string | null][] = [
		['Delta', 'Alpha', 'Kilo'],
		['Charlie', null, 'Hotel'],
		['Bravo', '', null],
		['Echo', 'Able', ''],
	];

	it.each([
		['english', ['Alpha', 'Charlie', 'Bravo', 'Able']],
		['japanese', ['Kilo', 'Hotel', 'Bravo', 'Echo']],
		['romaji', ['Delta', 'Charlie', 'Bravo', 'Echo']],
	] as const)('falls back to the romaji title in %s, never to the other language', (language, expected) => {
		expect(named.map(([title, eng, jap]) => resolveTitle(title, eng, jap, language))).toEqual(expected);
	});
});

describe('estimateFinale', () => {
	it('counts a week per episode from the premiere, to the week after the last slot', () => {
		expect(estimateFinale(tv)).toEqual({ date: '2026-12-25' });
		expect(estimateFinale({ ...tv, aired_from: '2026-12-20', episodes: 3 })).toEqual({ date: '2027-01-10' });
	});

	it('gives a reason rather than a date where no week count holds', () => {
		expect(estimateFinale({ ...tv, media_type: 'ONA' })).toHaveProperty('reason');
		expect(estimateFinale({ ...tv, episodes: null })).toHaveProperty('reason');
		expect(estimateFinale({ ...tv, episodes: 14 })).toHaveProperty('reason');
		expect(estimateFinale({ ...tv, episodes: 13 })).toHaveProperty('date');
		expect(estimateFinale({ ...tv, aired_from: null })).toHaveProperty('reason');
		expect(estimateFinale({ ...tv, aired_from: '2026-13-02' })).toHaveProperty('reason');
	});

	it('never parses a date from the string', () => {
		expectNoDateParsedFromString(() => estimateFinale(tv));
	});
});

describe('airingUntil', () => {
	const now = new Date(2026, 11, 22);

	it('takes the latest main-story finale still ahead, past a later side story', () => {
		expect(airingUntil([media('2026-12-28'), media(null), media('2027-02-24', 'side_story')], now)).toBe('2026-12-28');
		expect(airingUntil([media('2026-12-28'), media('2027-01-30', 'alternative_version')], now)).toBe('2027-01-30');
	});

	it('falls back to the latest date still ahead when no main finale ahead is dated', () => {
		expect(airingUntil([media(null), media('2026-12-30', 'side_story')], now)).toBe('2026-12-30');
		// A main date already passed is a status MAL hasn't caught up on: the running side story wins.
		expect(airingUntil([media('2026-12-20'), media('2026-12-30', 'side_story')], now)).toBe('2026-12-30');
		expect(airingUntil([media(null)], now)).toBeNull();
	});

	it('keeps a passed date only when every airing media is dated', () => {
		expect(airingUntil([media('2026-12-20'), media('2026-12-21', 'side_story')], now)).toBe('2026-12-21');
		expect(airingUntil([media(null), media('2026-12-21', 'side_story')], now)).toBeNull();
		expect(airingUntil([media('2026-12-20'), media(null, 'main', 'Finished Airing')], now)).toBe('2026-12-20');
	});

	it('takes an end MAL gives only as a year, behind a date in the same year', () => {
		expect(airingUntil([media(2027)], now)).toBe('2027');
		expect(airingUntil([media(2027), media('2027-03-28')], now)).toBe('2027-03-28');
		expect(airingUntil([media(2028), media('2027-03-28')], now)).toBe('2028');
		// The running year is still ahead, so a passed date gives way to it.
		expect(airingUntil([media(2026), media('2026-12-20')], now)).toBe('2026');
		expect(airingUntil([media(2025), media('2026-12-30', 'side_story')], now)).toBe('2026-12-30');
	});

	it('ignores a finished media, whose end says nothing about what airs now', () => {
		expect(airingUntil([media('2026-12-28'), media('2027-03-01', 'main', 'Finished Airing')], now)).toBe('2026-12-28');
	});
});

describe('airingTip', () => {
	it("lists every airing media when the until can't tell their finales", () => {
		expect(airingTip([media(null)])).toHaveLength(1);
		expect(airingTip([media('2026-12-28'), media('2027-02-24')])).toHaveLength(2);
		expect(airingTip([media('2026-12-28'), media(null, 'main', 'Finished Airing')])).toEqual([]);
		expect(airingTip([media(null), media('2026-01-01', 'main', 'Finished Airing')])).toHaveLength(1);
		// A year alone is an end the until can name.
		expect(airingTip([media(2027)])).toEqual([]);
	});
});

describe('describeFinale', () => {
	const now = new Date(2026, 11, 22);
	const text = (m: Parameters<typeof describeFinale>[0]) => describeFinale(m, now).text;

	it("prefers MAL's date, then the estimate, then the reason", () => {
		expect(text({ ...tv, aired_to: '2026-12-24' })).toBe('Ends Dec 24');
		expect(text({ ...tv, aired_to: '2026-12-20' })).toBe('Ended Dec 20');
		// A past date at no more precision than MAL may have padded it to.
		expect(text({ ...tv, aired_to: '2026-12-01' })).toBe('Ended Dec 2026');
		expect(text(tv)).toBe('Estimated to end around Dec 25');
		expect(text({ ...tv, episodes: 10 })).toBe('Estimated to end around Dec 11, which has passed');
		expect(text({ ...tv, aired_from: '2026-12-01', episodes: 3 })).toBe('Estimated to end around Dec 22');
		expect(text({ ...tv, episodes: 24 })).toBe('No estimate, since a show this long often pauses between cours');
	});

	it.each([
		[2027, 'Ends in 2027'],
		// Passed only once the year is over.
		[2026, 'Ends in 2026'],
		[2025, 'Ended in 2025'],
	])('names an end MAL gives only as the year %i, never the estimate', (aired_to_year, shown) => {
		expect(describeFinale({ ...tv, aired_to_year }, now)).toEqual({ text: shown, estimated: false });
	});

	it('never parses a date from the string', () => {
		expectNoDateParsedFromString(() => describeFinale({ ...tv, aired_to: '2026-12-24' }, now));
	});

	it('marks only an estimate as one', () => {
		expect(describeFinale(tv, now).estimated).toBe(true);
		expect(describeFinale({ ...tv, aired_to: '2026-12-20' }, now).estimated).toBe(false);
		expect(describeFinale({ ...tv, media_type: 'ONA' }, now).estimated).toBe(false);
	});
});
