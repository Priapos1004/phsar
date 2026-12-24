import type { Recommendation } from '#lib/types/api.ts';

/** A ranked tile's verdict and reasons. Shared (rules/tests.md, "A cross-file invariant needs an
 *  importable form"). */
export function recommendation(overrides: Partial<Recommendation> = {}): Recommendation {
	return { verdict: 'recommended', held: false, hot: [], lines: [], ...overrides };
}
