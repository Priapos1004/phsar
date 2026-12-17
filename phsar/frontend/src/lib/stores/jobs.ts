import { get, writable } from 'svelte/store';
import type { Job } from '#lib/types/api.ts';
import { createBumpStore } from '#lib/stores/_bumpStore.ts';

// Anything that enqueues a job bumps this so the bell refetches /jobs/mine
// immediately, instead of waiting for its idle poll, or seeds an optimistic row
// (below), which puts the bell on its active pace.
export const [jobsRefresh, bumpJobsRefresh] = createBumpStore();

// Merge/Split candidate cards bump this after a successful merge / dismiss
// / split / dismiss action so the bell's pinned reminder reflects the new
// pending count without waiting for its next idle poll. Same pattern as
// jobsRefresh — pages bump after a state-changing action, bell subscribes
// and refetches in milliseconds.
export const [curationRefresh, bumpCurationRefresh] = createBumpStore();

// The catalogue changed under whatever caches it, as far as this client can see: a scrape
// of yours landing, a merge, split or remove, or a maintenance window closing — the
// nightly sweeps and a restore run in one. Anything this tab neither did nor saw goes
// unseen until a reload: a window between two status checks or while the page is hidden,
// another user's scrape, another tab's or admin's curation.
export const [catalogueChanged, bumpCatalogueChanged] = createBumpStore();

/**
 * In-memory list of jobs that callers (e.g. BackupsCard, /library/add) push
 * right after a successful enqueue, so the bell can render the queued row
 * synchronously without waiting for the next /jobs/mine fetch to round-trip.
 *
 * The bell merges these with its fetched list (deduped by UUID, fetched
 * wins) and calls `reconcileOptimisticJobs(fresh)` after every fetch.
 */
export const optimisticJobs = writable<Job[]>([]);

export function addOptimisticJob(job: Job): void {
	// svelte/store writables notify on every set/update regardless of whether
	// the value reference changed, so dedupe outside `update()` to avoid
	// firing every subscriber on a no-op re-add.
	const current = get(optimisticJobs);
	if (current.some((j) => j.uuid === job.uuid)) return;
	optimisticJobs.set([job, ...current]);
}

export function reconcileOptimisticJobs(fetched: Job[]): void {
	// Called after every /jobs/mine poll.
	// Short-circuit when the store is empty OR no overlap with fetched so
	// idle polls don't churn the bell's $derived(mergedJobs) every tick.
	const current = get(optimisticJobs);
	if (current.length === 0) return;
	const fetchedUuids = new Set(fetched.map((j) => j.uuid));
	const next = current.filter((j) => !fetchedUuids.has(j.uuid));
	if (next.length === current.length) return;
	optimisticJobs.set(next);
}

// Re-exported so callers take `onBump` from here, not from the underscore-private `_bumpStore.ts`.
export { onBump } from '#lib/stores/_bumpStore.ts';
