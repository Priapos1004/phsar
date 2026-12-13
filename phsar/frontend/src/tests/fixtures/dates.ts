import { expect, vi } from 'vitest';

/** Asserts that `run` builds a `Date`, and never one parsed from a string: the calendar-date
 *  guard in rules/frontend.md. A `Date` built from numeric parts is fine. */
export function expectNoDateParsedFromString(run: () => void): void {
	const RealDate = globalThis.Date;
	const built: unknown[][] = [];
	vi.stubGlobal(
		'Date',
		class extends RealDate {
			constructor(...args: unknown[]) {
				built.push(args);
				// @ts-expect-error — forwarding a variadic Date construction
				super(...args);
			}
		},
	);
	try {
		run();
	} finally {
		vi.unstubAllGlobals();
	}
	expect(built.length).toBeGreaterThan(0);
	expect(built.filter((args) => typeof args[0] === 'string')).toEqual([]);
}
