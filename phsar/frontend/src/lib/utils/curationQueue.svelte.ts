import { onMount } from 'svelte';
import { api, ApiError } from '#lib/api.ts';
import { bumpCatalogueChanged, bumpCurationRefresh, curationRefresh, onBump } from '#lib/stores/jobs.ts';
import type { BackfillResult } from '#lib/types/api.ts';

/**
 * One curation card's pending rows, and what every such card does with them. Create it during
 * component init: it loads on mount and follows `curationRefresh` until unmount.
 */
export class CurationQueue<T extends { uuid: string }> {
	rows = $state<T[]>([]);
	/**
	 * Until the first answer. Later loads toggle only `refreshing`, so the keyed each-block stays
	 * mounted and Svelte diffs the list in place, without a scroll jump.
	 */
	loading = $state(true);
	refreshing = $state(false);
	redetecting = $state(false);
	busy = $derived(this.loading || this.refreshing || this.redetecting);
	/** The row the latest action was started on, while it runs. */
	busyUuid = $state<string | null>(null);
	error = $state('');
	/** What the last action did. A reload clears it and `error`, so set either after a bump. */
	info = $state('');

	readonly path: string;
	#kind: string;
	#latestLoad = 0;

	constructor(kind: 'merge' | 'split' | 'delete') {
		this.#kind = kind;
		this.path = `/admin/${kind}-candidates`;
		onMount(() => void this.load());
		$effect(() => onBump(curationRefresh, () => void this.load()));
	}

	async load() {
		// Two quick actions overlap their reloads, and the older answer still lists the row the
		// second one decided, so only the latest one lands.
		const thisLoad = ++this.#latestLoad;
		this.refreshing = true;
		this.error = '';
		this.info = '';
		try {
			const rows = await api.get<T[]>(this.path);
			if (thisLoad === this.#latestLoad) this.rows = rows;
		} catch (err) {
			if (thisLoad === this.#latestLoad) {
				this.error = err instanceof ApiError ? err.detail : `Failed to load ${this.#kind} candidates`;
			}
		} finally {
			if (thisLoad === this.#latestLoad) {
				this.refreshing = false;
				this.loading = false;
			}
		}
	}

	async redetect() {
		this.redetecting = true;
		this.error = '';
		this.info = '';
		try {
			const { inserted } = await api.post<BackfillResult>(`${this.path}/backfill`, {});
			// Even with nothing new: a run can also withdraw rows that no longer fit.
			bumpCurationRefresh();
			this.info =
				inserted === 0
					? 'No new candidates found.'
					: `Flagged ${inserted} new candidate${inserted === 1 ? '' : 's'}.`;
		} catch (err) {
			this.error = err instanceof ApiError ? err.detail : 'Failed to re-run detection';
		} finally {
			this.redetecting = false;
		}
	}

	/**
	 * Decides a row through its `verb` endpoint and returns the answer, or null when that failed,
	 * with the reason in `error`. A dismissal or a removal answers nothing: undefined is a success.
	 */
	async decide<R>(uuid: string, verb: string, body: object = {}): Promise<R | null> {
		this.busyUuid = uuid;
		this.error = '';
		this.info = '';
		try {
			const answer = await api.post<R>(`${this.path}/${verb}`, body, { params: { uuid } });
			this.rows = this.rows.filter((row) => row.uuid !== uuid);
			bumpCurationRefresh();
			if (verb !== 'dismiss') bumpCatalogueChanged();
			return answer;
		} catch (err) {
			const { status, detail } = err instanceof ApiError ? err : { status: 0, detail: `Failed to ${verb}` };
			// The list can be out of date: the row was withdrawn (404), or decided or superseded
			// elsewhere (one of the reasons for a 409).
			if (status === 404 || status === 409) bumpCurationRefresh();
			this.error = status === 404 ? 'That candidate is no longer pending.' : detail;
			return null;
		} finally {
			// Another row's action may have started meanwhile, and its buttons stay disabled.
			if (this.busyUuid === uuid) this.busyUuid = null;
		}
	}
}
