import { api } from '#lib/api.ts';
import type { RatingScoreItem } from '#lib/types/api.ts';
import { invalidateRatingCoverage } from '#lib/stores/ratingCoverage.ts';
import { dropPersonalRows } from '#lib/stores/browseRows.ts';

/**
 * Session cache for `GET /ratings/scores` — the user's whole rating set.
 *
 * Three independent consumers read it: the `/ratings` page (list + stats), the
 * `/watchlist` Statistics subtab, and `RatingNeighbors` (mounted in RatingCard
 * and BulkRateDialog). It is the heaviest response in the app, so each of them
 * fetching its own copy is the single biggest avoidable cost on those pages —
 * `/ratings` -> `/watchlist?tab=stats` alone would pay for it twice.
 *
 * Coalescing alone would not fix that: those visits are sequential, not
 * concurrent, so this has to be a real cache — which means it can go stale, and
 * the write paths are responsible for saying so via `invalidateRatingScores`.
 * That is the same explicit post-mutation-refresh convention `refreshWatchlist`,
 * `refreshTags` and `refreshSpoilerVisibility` already follow.
 *
 * PER-USER data, so `clearRatingScores` is wired into the layout's
 * `clearPerUserStores` — on logout AND on an A->B user switch (which happens
 * without a null-token transition, since the login page sets the new token
 * directly). Contrast `filterOptions.ts`, which is catalogue-global and stays.
 */
let loadPromise: Promise<RatingScoreItem[]> | null = null;

/**
 * The user's rating set, fetched at most once per session (or per
 * invalidation). Concurrent callers share one in-flight request; a failure
 * clears the promise so a retry re-requests rather than replaying the error.
 */
export function ensureRatingScores(): Promise<RatingScoreItem[]> {
	if (loadPromise) return loadPromise;

	const pending = api.get<RatingScoreItem[]>('/ratings/scores');
	loadPromise = pending;

	// Clear on failure so a retry re-requests rather than replaying the error —
	// but only while this request is still the cached one. A rating write calling
	// `invalidateRatingScores` mid-flight, followed by a consumer starting a fresh
	// fetch, would otherwise let the older request's rejection drop the newer
	// promise from the cache. Nobody holding it is affected; the cost is that the
	// next mount misses and refetches. Attached as a side branch, so the caller
	// still sees the rejection.
	pending.catch(() => {
		if (loadPromise === pending) loadPromise = null;
	});

	return pending;
}

/**
 * Drop the cache after a rating write, so the next reader refetches.
 *
 * Must be called by EVERY path that creates, edits, deletes or rewatches a
 * rating — a missed site shows the user stale scores until they reload, which is
 * the failure mode a per-mount fetch didn't have.
 */
export function invalidateRatingScores(): void {
	loadPromise = null;
	// The per-anime coverage tiers are derived from the same ratings, and every
	// write path already routes through here — folding it in beats a second list
	// of call sites that has to stay in step with this one. `browseRows`' personal
	// entries, for the same reason.
	invalidateRatingCoverage();
	dropPersonalRows();
}

/** Clear on logout / user switch — see the note above on per-user data.
 *
 *  Deliberately an alias, not a copy: dropping the cache is one operation, and
 *  the two names exist only so a reader can grep for the reason it happened. */
export const clearRatingScores = invalidateRatingScores;
