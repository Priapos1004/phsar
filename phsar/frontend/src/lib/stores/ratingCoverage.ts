import { derived, writable } from 'svelte/store';
import { api } from '#lib/api.ts';
import type { AnimeRatingCoverage } from '#lib/types/api.ts';
import { coverageTier, type CoverageTier } from '#lib/utils/ratingCoverage.ts';

/**
 * anime UUID → the caller's rated state for it, which the galaxy's hover card names;
 * `ratingCoverage` below is its tier view. Anime the user has never rated are ABSENT,
 * not present with a falsy state, which is what keeps this bounded by their library
 * rather than the catalogue.
 *
 * LAZY, unlike `watchlistTags`, and for a reason that is about where it is read:
 * the bookmark set is read on the same pages watchlist writes happen, so an
 * eager refresh paints something. Coverage is read only on pages that host no
 * rating write (the `ensureRatingCoverage` callers). Refreshing on write would
 * fetch a library-sized aggregate that nothing mounted reads, once per rating, and
 * racing two of those can leave the older response winning. So the write path
 * only marks it stale, and the readers `ensure`.
 *
 * Deliberately NOT derived from `ratingScores` — that response carries only rated
 * media, so it has the numerator and never the denominator.
 */
export const ratedStates = writable<Map<string, AnimeRatingCoverage['state']>>(new Map());

/** anime UUID → the caller's score for it, from the same response, with the same keys. */
export const ratedScores = writable<Map<string, number>>(new Map());

/** anime UUID → that score's "Top N%" among the caller's own, as the search filter ranks it. */
export const ratedTopPercents = writable<Map<string, number>>(new Map());

/** The same map as coverage tiers, for the coverage marking on cards. */
export const ratingCoverage = derived(
	ratedStates,
	(states) => new Map<string, CoverageTier>([...states].map(([uuid, state]) => [uuid, coverageTier(state)]))
);

// One variable, not a `loaded` flag beside an in-flight handle: the promise's own
// identity is what tells a settling request whether it is still the current one.
// Without that check an invalidate landing mid-flight lets the pre-write response
// win and then marks the store fresh, so the staleness sticks until the next
// write.
let loadPromise: Promise<void> | null = null;

/**
 * Populate the store unless it is already current. Safe to call on every mount;
 * concurrent callers share the one request.
 *
 * Never rejects — its callers fire it unawaited, where a rejection would be an
 * unhandled one.
 */
export function ensureRatingCoverage(): Promise<void> {
	if (loadPromise) return loadPromise;

	const pending: Promise<void> = api
		.get<AnimeRatingCoverage[]>('/ratings/coverage')
		.then((entries) => {
			// Superseded by an invalidate or a user switch while in flight: drop it,
			// and leave the cache empty so the next reader refetches.
			if (loadPromise !== pending) return;
			ratedStates.set(new Map(entries.map((e) => [e.anime_uuid, e.state])));
			ratedScores.set(new Map(entries.map((e) => [e.anime_uuid, e.score])));
			ratedTopPercents.set(new Map(entries.map((e) => [e.anime_uuid, e.top_percent])));
		})
		.catch(() => {
			// Not authenticated / restricted user / transient error — clear the cache
			// so a retry re-requests rather than replaying the failure.
			if (loadPromise === pending) loadPromise = null;
		});

	loadPromise = pending;
	return pending;
}

/**
 * Mark stale after a rating write. Called from `invalidateRatingScores`, which
 * every write path already has to call — so there is no second list of sites to
 * keep in step.
 */
export function invalidateRatingCoverage(): void {
	loadPromise = null;
}

/** Clear on logout / user switch — the map itself, so the next user cannot see
 *  the previous one's states in the gap before their own fetch lands. */
export function clearRatingCoverage(): void {
	loadPromise = null;
	ratedStates.set(new Map());
	ratedScores.set(new Map());
	ratedTopPercents.set(new Map());
}
