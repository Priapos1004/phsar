<script lang="ts">
	// A search past the search page's `SEARCH_LIMIT`: the same search — its token, or none
	// for the default one — up to the endpoint's own limit, as poster tiles. A sort change stays here.
	import { hugLines } from '#lib/utils/hugLines.ts';
	import { getContext } from 'svelte';
	import { page } from '$app/state';
	import Notice from '#lib/components/Notice.svelte';
	import ExpressionText from '#lib/components/ExpressionText.svelte';
	import SeeAllResults from '#lib/components/SeeAllResults.svelte';
	import { searchRows, settledSearch, verifiedToken } from '#lib/stores/browseRows.ts';
	import { ensureRatingCoverage } from '#lib/stores/ratingCoverage.ts';
	import { defaultSearchView } from '#lib/stores/userSettings.ts';
	import type { AnimeSearchResult, MediaSearchResult } from '#lib/types/api.ts';
	import * as cls from '#lib/styles/classes.ts';
	import { buildDetailHref, navigateToSearch } from '#lib/utils/navigation.ts';
	import {
		GUEST_STRIPPED_NOTICE,
		defaultSearch,
		SEARCH_FETCH,
		SEARCH_MODE_LABELS,
		SEE_ALL_LIMIT,
		SEE_ALL_STEP,
		filterChips,
		omitKeys,
		stripForGuest,
		type MediaSearchFilters,
		type SortDir,
		type SortKey,
		type ViewType,
	} from '#lib/utils/search.ts';


	const getUserRole = getContext<() => string | null>('userRole');
	let isGuest = $derived(getUserRole?.() === 'restricted_user');
	let defaultView = $derived($defaultSearchView);

	// A derived, as on the search page: stripping `?focus=` after a return re-derives the
	// same token, so the load below doesn't run again and collapse the restored list.
	let token = $derived(page.url.searchParams.get('q'));
	let params = $state<MediaSearchFilters | null>(null);
	let rows = $state<(AnimeSearchResult | MediaSearchResult)[] | null>(null);
	let pending = $state(false);
	let notice = $state('');
	let strippedForGuest = $state(false);
	let grain = $derived<ViewType>(params?.view_type ?? defaultView);
	let query = $derived(params?.query?.trim() ?? '');
	let chips = $derived(params ? filterChips(params, grain) : []);

	let request = 0;
	// Reading `defaultView` re-runs the default search once settings resolve.
	$effect(() => {
		void load(token ? verifiedToken(token) : defaultSearch(defaultView));
	});

	async function load(search: Promise<MediaSearchFilters> | MediaSearchFilters) {
		const id = ++request;
		rows = null;
		pending = false;
		notice = '';
		try {
			const parsed = await search;
			if (id !== request) return;
			const stripped = isGuest ? stripForGuest(parsed) : { params: parsed, stripped: false };
			strippedForGuest = stripped.stripped;
			params = stripped.params;
			if (grain === 'anime' && !isGuest) void ensureRatingCoverage();
			// The search page's rows: the whole search when they fit in the first step, since it
			// asked for more.
			const head = settledSearch('search', params, grain, SEARCH_FETCH);
			if (head) {
				rows = head.slice(0, SEE_ALL_STEP);
				pending = head.length > SEE_ALL_STEP;
				if (!pending) return;
			}
			const results = await searchRows('search-all', params, grain, SEE_ALL_LIMIT);
			if (id === request) rows = results;
		} catch (err) {
			if (id === request) notice = err instanceof Error ? err.message : 'An unexpected error occurred';
		} finally {
			if (id === request) pending = false;
		}
	}

	function setSort(change: { sort: SortKey; sort_dir?: SortDir }) {
		if (!params) return;
		params = { ...omitKeys(params, ['sort', 'sort_dir']), ...change, view_type: grain };
		void navigateToSearch(params, '/search/all');
	}
</script>

<svelte:head><title>All results — Phsar</title></svelte:head>

<SeeAllResults
	back={{ q: token, from: 'search' }}
	title={query ? `All results for “${query}”` : 'All results'}
	{grain}
	{params}
	{rows}
	{pending}
	limit={SEE_ALL_LIMIT}
	{notice}
	{isGuest}
	onSort={setSort}
	tileHref={(uuid) => buildDetailHref(grain, uuid, { from: 'search-all', q: token })}
>
	{#if strippedForGuest}
		<Notice>{GUEST_STRIPPED_NOTICE}</Notice>
	{/if}
	<!-- What the search filters by, to read rather than to change: the chips are /search's
	     own labels without their ×, and changing them is the search page's job (the back
	     link). The mode only means something with a query; the count already names the view. -->
	{#if params && (query || chips.length)}
		<div class="{cls.cardGlass} space-y-2 rounded-xl border border-border px-4 py-3">
			{#if query}
				<p class="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
					{SEARCH_MODE_LABELS[params.search_type]} search
				</p>
			{/if}
			{#if chips.length}
				<div class="flex flex-wrap gap-1.5">
					{#each chips as chip (chip.id)}
						<span class="rounded-2xl border border-primary/40 bg-primary/10 px-3 py-0.5 text-sm font-medium text-primary" {@attach hugLines}>{#if chip.name}<span class="font-bold text-card-foreground/70">{chip.name}</span>{/if}
							<ExpressionText parts={chip.parts} /></span>
					{/each}
				</div>
			{/if}
		</div>
	{/if}
</SeeAllResults>
