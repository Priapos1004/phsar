import { writable, derived } from 'svelte/store';
import { api } from '#lib/api.ts';
import { dropPersonalRows } from '#lib/stores/browseRows.ts';
import type { WatchlistMediaTag, WatchlistMediaTags } from '#lib/types/api.ts';

// media UUID → the tag it's watchlisted under. Drives the bookmark icon state
// (present/absent) AND the tag color the bookmark renders in, everywhere a media
// appears (media page, anime page, search cards). Mirrors the spoilerVisibility
// store; refreshed on login + after any watchlist mutation.
export const watchlistTags = writable<Map<string, WatchlistMediaTag>>(new Map());

// anime UUID → its entries, in the store's order. An anime bookmark's colours and its
// tooltip's lines both come from them through `listLines`.
export const watchlistAnimeEntries = derived(watchlistTags, ($map) => Map.groupBy($map.values(), (e) => e.anime_uuid));

// anime UUID → the best priority among its entries (1 is high): the galaxy's Find picks.
export const watchlistAnimePriority = derived(watchlistTags, ($map) => {
	const best = new Map<string, number>();
	for (const e of $map.values()) best.set(e.anime_uuid, Math.min(best.get(e.anime_uuid) ?? e.priority, e.priority));
	return best;
});

/** Re-fetch the watchlisted-media→tag set. Call after any watchlist add/remove. */
export async function refreshWatchlist(): Promise<void> {
	// `browseRows`' personal entries, and every write already routes here.
	dropPersonalRows();
	try {
		const res = await api.get<WatchlistMediaTags>('/watchlist/media-tags');
		watchlistTags.set(new Map(res.entries.map((e) => [e.media_uuid, e])));
	} catch {
		// Not authenticated / restricted user / transient error — keep current state.
	}
}

/** Clear on logout / user switch. */
export function clearWatchlist(): void {
	watchlistTags.set(new Map());
}
