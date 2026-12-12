import type { Tag, WatchlistOut } from '#lib/types/api.ts';

/** The default list the watchlist dialogs' suites seed the tags store with; every
 *  `watchlistOut` entry sits on it unless a test says otherwise. */
export const WATCHLIST_TAG: Tag = {
	uuid: 'tag00000-0000-0000-0000-000000000000',
	name: 'Watchlist',
	color: '#f80',
	is_default: true,
	entry_count: 1,
	anime_count: 1,
	created_at: '2026-01-01T00:00:00Z',
	modified_at: '2026-01-01T00:00:00Z',
};

/** A stored entry as the watchlist GETs return it, every field defaulted so a test states
 *  only the fields it is about. Shared (rules/tests.md, "A cross-file invariant needs an
 *  importable form"). */
export function watchlistOut(overrides: Partial<WatchlistOut> = {}): WatchlistOut {
	return {
		uuid: crypto.randomUUID(),
		priority: 3,
		note: null,
		tag: { uuid: WATCHLIST_TAG.uuid, name: WATCHLIST_TAG.name, color: WATCHLIST_TAG.color },
		media_uuid: crypto.randomUUID(),
		media_title: 'M',
		media_cover_image: null,
		anime_uuid: 'anime-1',
		anime_title: 'A',
		created_at: '2026-01-01T00:00:00Z',
		modified_at: '2026-01-01T00:00:00Z',
		...overrides,
	};
}
