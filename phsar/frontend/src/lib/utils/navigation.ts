import { goto } from '$app/navigation';
import type { ReadonlyURL } from '$app/state';
import { get } from 'svelte/store';
import { isDefaultSearch, type MediaSearchFilters } from '#lib/utils/search.ts';
import { defaultSearchView } from '#lib/stores/userSettings.ts';
import { api, ApiError } from '#lib/api.ts';
import type { BrowsePageKey, SearchTokenResponse } from '#lib/types/api.ts';
import { token } from '#lib/stores/auth.ts';
import { captureReturnTarget } from '#lib/utils/resumeSession.ts';
import { FOCUS_PARAM } from '#lib/utils/scrollFocus.ts';

/** Whole-row click → navigate, shared by the ratings + watchlist tables. Preserves
 * native new-tab (modifier / middle click) and lets a real `<a>` inside the row handle
 * its own clicks (keyboard focus + open-in-new-tab). */
export function rowClickNavigate(e: MouseEvent, href: string): void {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
    if ((e.target as HTMLElement).closest('a')) return;
    goto(href);
}

/** Closed set of origin markers that detail pages handle. `search` returns to `/search`,
 * on the `q` token or bare for the default search.
 * Extend this union (and BackLink.svelte's `target` switch) when a new
 * entry point needs a labeled back button — and, for one carrying an id the
 * way `job` does, `DetailHrefOptions`, `buildDetailHref` and `detailOrigin`. */
export type DetailOrigin =
    | 'library' | 'job' | 'completion' | 'curation' | 'ratings' | 'ratings-stats' | 'watchlist' | 'browse'
    | 'carousel' | 'search' | 'search-all' | 'home' | 'discover' | 'galaxy';

// Every page mapped, so a new browse page fails to compile until its way back is chosen.
const PAGE_ORIGIN = { home: 'home', news: 'browse', discover: 'discover' } as const satisfies Record<BrowsePageKey, DetailOrigin>;

/** The origin a carousel's tiles and see-all link back through: the page laying it out. */
export function carouselOrigin(page?: BrowsePageKey | null): DetailOrigin {
    return page ? PAGE_ORIGIN[page] : 'browse';
}

export interface DetailHrefOptions {
    /** The search a `search` or `search-all` origin returns to; the default search has none. */
    q?: string | null;
    /** Origin marker the detail page reads to render a labeled back button like
     * "Back to library". */
    from?: DetailOrigin | null;
    /** Job uuid carried alongside `from: 'job'` so the back button can link
     * to that specific `/admin/jobs/[uuid]` row (the admin came from a sweep
     * audit). Propagated on anime↔media jumps like `q`/`from`. */
    job?: string | null;
    /** Carousel key carried alongside `from: 'carousel'`, so the back button can link
     * to that carousel's see-all page. Propagated like `job`. */
    carousel?: string | null;
    /** Uuid of the list item this detour started from, so the back button can
     * scroll it into view — see `utils/scrollFocus`. Propagated on anime↔media
     * jumps like `q`/`from`. */
    focus?: string | null;
}

/** The two detail grains, and therefore the two top-level detail routes
 * (`/anime`, `/media`). Exported so `utils/filterLifecycle` derives its
 * detour set from here instead of restating the pair — adding a third grain
 * or renaming one otherwise needs two edits with nothing linking them, and
 * the miss is silent. */
export const DETAIL_TYPES = ['anime', 'media'] as const;
export type DetailType = (typeof DETAIL_TYPES)[number];

export function buildDetailHref(
    type: DetailType,
    uuid: string,
    opts?: DetailHrefOptions,
): string {
    const params = new URLSearchParams({ uuid });
    if (opts?.q) params.set('q', opts.q);
    if (opts?.from) params.set('from', opts.from);
    if (opts?.job) params.set('job', opts.job);
    if (opts?.carousel) params.set('carousel', opts.carousel);
    if (opts?.focus) params.set(FOCUS_PARAM, opts.focus);
    return `/${type}?${params.toString()}`;
}

/**
 * The origin a detail page arrived with — the bag every anime↔media hop forwards whole.
 *
 * This page IS the item that was clicked, so its own uuid is the focus unless a deeper
 * hop already named one — see `utils/scrollFocus`.
 */
export function detailOrigin(url: ReadonlyURL): DetailHrefOptions {
    const p = url.searchParams;
    return {
        q: p.get('q'),
        from: p.get('from') as DetailOrigin | null,
        job: p.get('job'),
        carousel: p.get('carousel'),
        focus: p.get(FOCUS_PARAM) ?? p.get('uuid'),
    };
}

/**
 * The absolute, shareable form of a detail link — what goes to a share sheet.
 *
 * Deliberately **bare**: it carries none of the params recording how the *sharer*
 * arrived, which mean nothing to a recipient, and the search token alone is ~1400
 * characters of noise in a chat. Built from the uuid for that reason rather than
 * read off the address bar, which is carrying all of them.
 */
export function absoluteDetailUrl(type: DetailType, uuid: string, origin: string): string {
    return `${origin}${buildDetailHref(type, uuid)}`;
}

/** Jump to an anime-view search filtered to a single studio ("other anime from this
 * studio"). Shared by the detail pages and the stats charts so the filter shape can't
 * drift between them. `scope` adds the caller's own filters. */
export function searchByStudio(studio: string, scope: Partial<MediaSearchFilters> = {}): void {
	void navigateToSearch({ query: '', search_type: 'title', view_type: 'anime', studio_name: [studio], ...scope });
}

/** The same jump for an original source ("other anime adapted from light novels"). */
export function searchBySource(source: string, scope: Partial<MediaSearchFilters> = {}): void {
	void navigateToSearch({ query: '', search_type: 'title', view_type: 'anime', original_source: [source], ...scope });
}

/** A search page on its token, or bare for the default search, which has none. */
export const searchHref = (path: '/search' | '/search/all', searchToken: string | null | undefined) =>
    searchToken ? `${path}?q=${encodeURIComponent(searchToken)}` : path;

/** Create a search token from the filters and navigate to `path` with it — /search, or
 * a search's see-all page. A search asking for nothing goes there bare, as the default
 * search. Best-effort and
 * fire-and-forget: a 401 redirects to login; any other failure is logged, not thrown,
 * so any caller can invoke it without a `.catch` and never trip an unhandled promise
 * rejection. */
export async function navigateToSearch(params: MediaSearchFilters, path: '/search' | '/search/all' = '/search') {
    if (isDefaultSearch(params, get(defaultSearchView))) return goto(path);
    try {
        const data = await api.post<SearchTokenResponse>('/filters/create-token', params);
        goto(searchHref(path, data.token));
    } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
            // Captured before the clear, as captureReturnTarget requires — the
            // caller may well be the ratings page's own chart, whose filters are
            // worth coming back to.
            const target = captureReturnTarget(new URL(window.location.href));
            token.set(null);
            window.location.href = target;
        } else {
            console.error('Search navigation failed:', err);
        }
    }
}
