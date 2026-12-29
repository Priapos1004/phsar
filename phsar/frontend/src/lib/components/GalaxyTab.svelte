<script lang="ts">
	/**
	 * Browse's Galaxy tab: the map of every anime (docs/features/galaxy.md), its colourings,
	 * the search's filters lighting up what they keep, finding a title, and a picked star's
	 * nearest neighbours with what they share. The map is the same for every viewer; the
	 * colourings read from the viewer's ratings (`personal`) are inert for a guest.
	 *
	 * The panel keeps a trail of the stars picked since it opened, so a hop to a neighbour
	 * can be walked back; closing it clears the trail. A return from an anime's page lands
	 * on its star again through the back link's `?focus=`; the colouring and the filters
	 * live in `galaxyView`, so they come back too.
	 */
	import { getContext, onMount } from 'svelte';
	import { page } from '$app/state';
	import ArrowLeft from '@lucide/svelte/icons/arrow-left';
	import SlidersHorizontal from '@lucide/svelte/icons/sliders-horizontal';
	import X from '@lucide/svelte/icons/x';
	import { api, ApiError } from '#lib/api.ts';
	import FilterSheet from '#lib/components/FilterSheet.svelte';
	import SortOptions from '#lib/components/SortOptions.svelte';
	import GalaxyMap from '#lib/components/GalaxyMap.svelte';
	import { Input } from '#lib/components/ui/input/index.ts';
	import * as Select from '#lib/components/ui/select/index.ts';
	import Tooltip from '#lib/components/Tooltip.svelte';
	import TypeToConfirmDialog from '#lib/components/TypeToConfirmDialog.svelte';
	import { ensureGenresLoaded, genreDescriptions } from '#lib/stores/genres.ts';
	import { galaxyRanks, settledGalaxyRanks } from '#lib/stores/browseRows.ts';
	import { galaxyView } from '#lib/stores/galaxyView.ts';
	import { ensureRatingCoverage, ratedScores, ratedStates, ratedTopPercents, ratingCoverage } from '#lib/stores/ratingCoverage.ts';
	import { addOptimisticJob, bumpJobsRefresh } from '#lib/stores/jobs.ts';
	import { pushToast } from '#lib/stores/toast.ts';
	import { userSettings } from '#lib/stores/userSettings.ts';
	import { watchlistAnimePriority } from '#lib/stores/watchlist.ts';
	import * as cls from '#lib/styles/classes.ts';
	import type { GalaxyMap as GalaxyMapData, GalaxyNeighbour, GalaxyShared, GalaxyStar } from '#lib/types/api.ts';
	import { formatScoreWithStep, formatShortDate, resolveTitle } from '#lib/utils/formatString.ts';
	import {
		NO_VALUE, RANK_ENDS, RANK_OPTIONS, RANK_RAMP, blankColour, dailyPicks, groupSizes, groupStats, isRank, mineColour,
		personal, rankName, starFigures, malScore, sameGroup, soleRegions, type GalaxyColour, type GroupRef, type Pick,
		type PickReason, type RankSort
	} from '#lib/utils/galaxy.ts';
	import { COVERAGE_STYLE, coverageRing } from '#lib/utils/ratingCoverage.ts';
	import { buildDetailHref } from '#lib/utils/navigation.ts';
	import { consumeFocus } from '#lib/utils/scrollFocus.ts';
	import { fetchAnimeSearchResults, fetchMatchingAnimeUuids, filterChips } from '#lib/utils/search.ts';

	const getUserRole = getContext<() => string | null>('userRole');
	let isGuest = $derived(getUserRole?.() === 'restricted_user');
	let isAdmin = $derived(getUserRole?.() === 'admin');
	let nameLanguage = $derived($userSettings?.name_language ?? 'english');

	// Raw: the payload is only ever replaced, and a proxy per star would tax every redraw.
	let map = $state.raw<GalaxyMapData | null>(null);
	let error = $state('');
	let colour = $derived($galaxyView.colour);
	let filters = $derived($galaxyView.filters);
	let filterCount = $derived(filterChips(filters, 'anime').length);
	let sheetOpen = $state(false);
	/** What the filters keep; null with no filters, or when asking for it failed. */
	let lit = $state<Set<string> | null>(null);
	let litFailed = $state(false);
	let current = $state.raw<Pick | null>(null);
	let selected = $derived(typeof current === 'string' ? current : null);
	let group = $derived(current != null && typeof current !== 'string' ? current : null);
	let neighbours = $state<GalaxyNeighbour[]>([]);
	let hovered = $state<string | null>(null);
	/** What was picked before this, oldest first: anime and groups in one trail. */
	let trail = $state.raw<Pick[]>([]);
	let panel = $state<HTMLElement | null>(null);

	const COLOURS: { value: GalaxyColour; label: string }[] = [
		{ value: 'sector', label: 'Sectors' },
		{ value: 'mine', label: 'My progress' }
	];
	const setColour = (c: GalaxyColour) => galaxyView.update((v) => ({ ...v, colour: c }));
	let rankLabel = $derived(isRank(colour) ? rankName(colour) : 'Rank by');

	let badgeTops = $derived(new Map((map?.stars ?? []).flatMap((s) => (s.top_percent == null ? [] : [[s.anime_uuid, s.top_percent] as const]))));
	/** The rankings the page already holds, by the rule `/search/anime/ranks` ranks by: the
	 *  stars' badge and the viewer's own "Top N%". Only the others are fetched. */
	let held: Partial<Record<RankSort, Map<string, number>>> = $derived({ top_rated: badgeTops, your_rating: $ratedTopPercents });
	/** The ranking to fetch, if any; a guest's personal ones would only answer 403. */
	let fetchSort = $derived(isRank(colour) && !(colour in held) && !(isGuest && personal(colour)) ? colour : null);
	let rankFailed = $state(false);
	/** Bumped when a fetch lands, so `ranks` reads the cache again: the cache is the one copy,
	 *  which a rating write can drop. */
	let arrived = $state(0);
	// Derived from the colouring rather than set by an effect, so it changes with the colour in
	// one update: the map's redraw runs before this component's effects, and would otherwise draw
	// the new colouring from the old ranking. One already in hand draws at once.
	let ranks = $derived.by(() => {
		if (!isRank(colour)) return null;
		void arrived;
		return held[colour] ?? (fetchSort && settledGalaxyRanks(fetchSort)) ?? null;
	});
	$effect(() => {
		const sort = fetchSort;
		rankFailed = false;
		if (!sort || ranks) return;
		// Its handler runs after the cache's own, which has stored the answer by then.
		galaxyRanks(sort).then(
			() => arrived++,
			() => fetchSort === sort && (rankFailed = true)
		);
	});
	let ratingStep = $derived(Number($userSettings?.rating_step ?? '0.5'));

	let starByUuid = $derived(new Map(map?.stars.map((s) => [s.anime_uuid, s])));
	let star = $derived(selected ? starByUuid.get(selected) : undefined);
	let sectorName = $derived(new Map(map?.sectors.map((g) => [g.number, g.name])));
	let regionName = $derived(new Map(map?.regions.map((g) => [g.number, g.name])));
	const title = (s: { title: string; name_eng: string | null; name_jap: string | null }) =>
		resolveTitle(s.title, s.name_eng, s.name_jap, nameLanguage);
	const groupName = (g: GroupRef) => (g.level === 'sector' ? sectorName : regionName).get(g.number) ?? '';
	const pickName = (p: Pick) => (typeof p === 'string' ? title(starByUuid.get(p)!) : groupName(p));
	const samePick = (a: Pick, b: Pick) => (typeof a === 'string' || typeof b === 'string' ? a === b : sameGroup(a, b));
	let stats = $derived(map && group ? groupStats(map.stars, group, $ratedScores) : null);
	let sectorSize = $derived(groupSizes(map?.stars ?? [], 'sector'));
	let regionSize = $derived(groupSizes(map?.stars ?? [], 'region'));
	/** With nothing picked the panel lists the sectors, biggest first: a phone has no hover
	 *  to explore the map with, and its names hide where they collide. */
	let sectorsBySize = $derived((map?.sectors ?? []).toSorted((a, b) => (sectorSize.get(b.number) ?? 0) - (sectorSize.get(a.number) ?? 0)));
	let sole = $derived(soleRegions(map?.regions ?? []));
	let sectorRegions = $derived(group?.level === 'sector' ? (map?.regions ?? []).filter((r) => r.sector === group.number) : []);
	/** A panel list's row, and its section heading. */
	const ROW = 'flex w-full gap-2.5 rounded-lg p-1.5 text-left hover:bg-white/5 focus-visible:bg-white/5';
	const HEADING = 'text-xs font-semibold tracking-wide text-white/50 uppercase';
	/** A region's sector. */
	let parentSector = $derived(group?.level === 'region' ? map?.regions.find((r) => r.number === group.number)?.sector : undefined);

	// Asked again whenever the filters change; a late answer for older ones is dropped.
	$effect(() => {
		const asked = filters;
		litFailed = false;
		if (!filterCount) {
			lit = null;
			return;
		}
		fetchMatchingAnimeUuids(asked).then(
			(uuids) => {
				if (filters === asked) lit = new Set(uuids);
			},
			() => {
				if (filters !== asked) return;
				lit = null;
				litFailed = true;
			}
		);
	});

	onMount(async () => {
		const returnedTo = consumeFocus(page.url);
		if (!isGuest) void ensureRatingCoverage();
		void ensureGenresLoaded();
		try {
			map = await api.get<GalaxyMapData>('/browse/galaxy');
		} catch (e) {
			error = e instanceof ApiError ? e.detail : 'Failed to load the map.';
			return;
		}
		if (returnedTo && starByUuid.has(returnedTo)) void load(returnedTo);
	});

	/** The panel's content is about to swap: a focused control inside it would vanish
	 *  under the keyboard, so focus moves to the panel itself first. */
	function keepFocus() {
		if (panel?.contains(document.activeElement)) panel.focus({ preventScroll: true });
	}

	async function load(p: Pick) {
		keepFocus();
		current = p;
		neighbours = [];
		hovered = null;
		if (typeof p !== 'string') return;
		try {
			const found = await api.get<GalaxyNeighbour[]>('/browse/galaxy/neighbours', {
				params: { anime_uuid: p },
			});
			// A later pick may have landed first.
			if (current === p) neighbours = found;
		} catch {
			// The panel still shows the star; its neighbours stay empty.
		}
	}

	function pick(p: Pick) {
		if (current != null && samePick(current, p)) return;
		if (current != null) trail = [...trail, current];
		void load(p);
	}

	function back() {
		const prev = trail[trail.length - 1];
		trail = trail.slice(0, -1);
		void load(prev);
	}

	function close() {
		keepFocus();
		trail = [];
		current = null;
		neighbours = [];
		hovered = null;
	}

	// ---- finding a title: the search's own title match, ranked as Search ranks it --------
	let findText = $state('');
	let found = $state<GalaxyStar[]>([]);
	let findOpen = $state(false);
	let findActive = $state(0);
	let findTimer: ReturnType<typeof setTimeout> | undefined;

	// The UTC day, so the picks turn over with Discover's mood.
	const day = new Date().toISOString().slice(0, 10);
	let picks = $derived(map ? dailyPicks(map.stars, $ratedTopPercents, $watchlistAnimePriority, day) : []);
	let options = $derived<{ star: GalaxyStar; why?: PickReason }[]>(findText.trim() ? found.map((star) => ({ star })) : picks);
	/** The options in runs of one reason, each run a captioned group. */
	let optionGroups = $derived.by(() => {
		const groups: { why?: PickReason; items: { star: GalaxyStar; i: number }[] }[] = [];
		options.forEach(({ star, why }, i) => {
			if (!groups.length || groups[groups.length - 1].why !== why) groups.push({ why, items: [] });
			groups[groups.length - 1].items.push({ star, i });
		});
		return groups;
	});
	const PICK_CAPTION: Record<PickReason, string> = {
		favourite: 'Your favourites',
		watchlist: 'On your watchlist',
		top: 'From the top 5%'
	};

	function suggest() {
		clearTimeout(findTimer);
		const query = findText.trim();
		if (!query) {
			found = [];
			findActive = 0;
			findOpen = true;
			return;
		}
		findTimer = setTimeout(async () => {
			// An answer counts only while the box still asks it: a later keystroke, a cleared
			// box or a pick all change the text.
			const current = () => findText.trim() === query;
			try {
				const rows = await fetchAnimeSearchResults({ query, search_type: 'title' }, 10);
				if (!current()) return;
				// An anime without a star yet has nowhere to go.
				found = rows.flatMap((r) => starByUuid.get(r.uuid) ?? []).slice(0, 8);
				findActive = 0;
				findOpen = true;
			} catch {
				if (current()) found = [];
			}
		}, 200);
	}

	function choose(s: GalaxyStar) {
		pick(s.anime_uuid);
		findText = '';
		found = [];
		// The emptied box would show the picks again under the star just chosen.
		findOpen = false;
	}

	function findKey(e: KeyboardEvent) {
		if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && options.length) {
			e.preventDefault();
			findOpen = true;
			findActive = (findActive + (e.key === 'ArrowDown' ? 1 : options.length - 1)) % options.length;
		} else if (e.key === 'Enter' && findOpen && options[findActive]) {
			e.preventDefault();
			choose(options[findActive].star);
		} else if (e.key === 'Escape') {
			findOpen = false;
		}
	}

	/** A format as "Mostly …" words it. */
	const FORMAT_PLURAL: Record<string, string> = {
		TVSpecial: 'TV specials', Movie: 'movies', OVA: 'OVAs', ONA: 'ONAs', Special: 'specials'
	};

	/** The backend ranks and cuts what a neighbour shares; this only words it. */
	const SHARED_LABEL: Record<GalaxyShared['kind'], (s: GalaxyShared) => string> = {
		synopsis: (s) => `Top ${Math.max(1, Math.round(s.chance * 100))}% synopsis similarity`,
		genre: (s) => s.name!,
		studio: (s) => `Studio: ${s.name}`,
		source: (s) => `Source: ${s.name}`,
		format: (s) => `Mostly ${FORMAT_PLURAL[s.name!] ?? s.name}`
	};

	let rebuildOpen = $state(false);
	let rebuilding = $state(false);
	let rebuildError = $state('');
	async function rebuild(confirm: string) {
		rebuilding = true;
		rebuildError = '';
		try {
			const { job_uuid } = await api.post<{ job_uuid: string }>('/admin/galaxy/rebuild', { confirm });
			// Seeds the bell until its next /jobs/mine fetch brings the real row.
			addOptimisticJob({
				uuid: job_uuid, kind: 'galaxy_rebuild', version: 2, status: 'queued', payload: {}, stage: null,
				items_total: null, items_done: 0, result_summary: null, error_message: null,
				created_at: new Date().toISOString(), started_at: null, finished_at: null
			});
			bumpJobsRefresh();
			rebuildOpen = false;
			pushToast('Map rebuild queued. The new map shows on your next visit.');
		} catch (e) {
			rebuildError = e instanceof ApiError ? e.detail : 'Failed to queue the rebuild.';
		} finally {
			rebuilding = false;
		}
	}

	// Over the map's stars: the filters also keep anime scraped since the last placement,
	// which have no star to light yet.
	let mineCounts = $derived.by(() => {
		const c = { none: 0, some: 0, main: 0, all: 0 };
		for (const s of map?.stars ?? []) if (!lit || lit.has(s.anime_uuid)) c[$ratingCoverage.get(s.anime_uuid) ?? 'none']++;
		return c;
	});
	let litCount = $derived(mineCounts.none + mineCounts.some + mineCounts.main + mineCounts.all);
</script>

<!-- Inert, not disabled (rules/frontend.md, "Tooltips"). -->
{#snippet colourPill(c: { value: GalaxyColour; label: string }, inert: boolean, props: Record<string, unknown>)}
	<button
		{...props}
		type="button"
		aria-pressed={colour === c.value}
		aria-disabled={inert}
		class="{cls.pagePill} {colour === c.value ? cls.pagePillOn : cls.pagePillOff}"
		onclick={() => !inert && setColour(c.value)}
	>
		{c.label}
	</button>
{/snippet}

{#snippet dot(color: string, ring?: string)}
	<span class="inline-block size-2.5 shrink-0 rounded-full" style="background:{color};{ring ? `box-shadow:0 0 0 1.5px ${ring}` : ''}"></span>
{/snippet}

{#snippet genreHint(genre: string)}
	{@const description = $genreDescriptions.get(genre.toLowerCase())}
	<!-- Plain text, not a control, so a tap opens the tooltip too. -->
	{#if description}<Tooltip text={description} class={cls.tooltipHint}>{genre}</Tooltip>{:else}{genre}{/if}
{/snippet}

{#snippet groupLink(g: GroupRef)}
	<button type="button" class="text-left text-white/85 hover:text-white hover:underline" onclick={() => pick(g)}>{groupName(g)}</button>
{/snippet}

{#snippet groupList(level: GroupRef['level'], groups: { number: number; name: string }[])}
	{@const size = level === 'sector' ? sectorSize : regionSize}
	<ul class="-mx-1.5 space-y-0.5">
		{#each groups as g (g.number)}
			<li>
				<button type="button" class="{ROW} justify-between" onclick={() => pick({ level, number: g.number })}>
					<span class="min-w-0">{g.name}</span>
					<span class="shrink-0 text-xs text-white/50 tabular-nums">{size.get(g.number) ?? 0}</span>
				</button>
			</li>
		{/each}
	</ul>
{/snippet}

<!-- The rated coverage's ring and band, as the search card draws them, the band narrower to
     suit a small cover, so the panel's covers show at a glance which anime are already rated.
     Find passes `framed` false: its covers are too small for a frame to read. -->
{#snippet cover(s: GalaxyStar | GalaxyNeighbour, size: string, framed = true)}
	{@const tier = framed ? $ratingCoverage.get(s.anime_uuid) : undefined}
	{@const coverage = tier ? COVERAGE_STYLE[tier] : null}
	<span class="relative block {size} shrink-0 rounded-md bg-white/10" style:box-shadow={coverage ? coverageRing(coverage, 1.5, 0.75) : undefined}>
		{#if s.cover_image}
			<img src={s.cover_image} alt="" loading="lazy" class="size-full rounded-[inherit] object-cover" />
		{/if}
		{#if coverage}
			<span class="coverage-band" style:--band-w="3px" style:background={coverage.band} role="img" aria-label={coverage.label}></span>
		{/if}
	</span>
{/snippet}

{#if error}
	<p class={cls.noticeCard}>{error}</p>
{:else if !map}
	<div class="{cls.galaxyMapHeight} animate-pulse rounded-xl border border-white/10 bg-white/5"></div>
{:else if map.stars.length === 0}
	<p class={cls.noticeCard}>The map has not been drawn yet. It appears after the first rebuild.</p>
{:else}
	<div class="space-y-3">
		<div class="relative flex flex-wrap items-center gap-2">
			{#each COLOURS as c (c.value)}
				{@const inert = personal(c.value) && isGuest}
				{#if inert}
					<Tooltip text="Your ratings colour the map once you have an account">
						{#snippet trigger(props)}{@render colourPill(c, inert, props)}{/snippet}
					</Tooltip>
				{:else}
					{@render colourPill(c, inert, {})}
				{/if}
			{/each}
			<!-- One pill for every ranking, the menu the search sorts by; "Rank by" until one is
			     picked, so it reads as a choice to make rather than as a colouring that is on. -->
			<Select.Root type="single" value={isRank(colour) ? colour : ''} onValueChange={(v) => v && setColour(v as RankSort)}>
				<Select.Trigger
					size="sm"
					aria-label="Rank the stars by"
					class="{cls.pagePill} {isRank(colour) ? cls.pagePillOn : cls.pagePillOff} shadow-none data-[placeholder]:text-white/60"
				>
					<!-- Every label stacked in one cell, only the shown one visible, the rest in the "on"
					     weight: the pill keeps the widest one's width, so picking or leaving a ranking
					     never moves the pills after it. -->
					<span class="grid text-left">
						{#each ['Rank by', ...RANK_OPTIONS.map((o) => o.label)] as label (label)}
							<span class="col-start-1 row-start-1 {label === rankLabel ? '' : 'invisible font-medium'}">{label}</span>
						{/each}
					</span>
				</Select.Trigger>
				<SortOptions options={RANK_OPTIONS} {isGuest} align="start" />
			</Select.Root>
			<button
				type="button"
				class="relative inline-flex items-center gap-1.5 {cls.pagePill} {filterCount ? cls.pagePillOn : cls.pagePillOff}"
				onclick={() => (sheetOpen = true)}
			>
				<SlidersHorizontal class="size-4" /> Filters
				{#if filterCount}<span class={cls.countBadge}>{filterCount}</span>{/if}
			</button>
			<!-- The minimum moves it to a line of its own where Filters would leave too little to type
			     in. Positioned from `sm` only: on a phone the suggestions take the whole row's width,
			     so a title still fits. -->
			<div class="min-w-48 max-sm:flex-1 sm:relative sm:ml-auto sm:w-64">
				<Input
					type="text"
					role="combobox"
					aria-label="Find an anime on the map"
					aria-expanded={findOpen && options.length > 0}
					aria-controls="galaxy-find"
					aria-activedescendant={findOpen && options[findActive] ? `galaxy-find-${findActive}` : undefined}
					aria-autocomplete="list"
					autocomplete="off"
					placeholder="Find an anime"
					class="{cls.pageControl} px-3 placeholder:text-white/40"
					bind:value={findText}
					oninput={suggest}
					onkeydown={findKey}
					onfocus={() => (findOpen = true)}
					onblur={() => (findOpen = false)}
				/>
				{#if findOpen && options.length}
					<!-- preventDefault keeps focus in the input, so picking an option never leaves
					     focus on a node the list is about to drop. -->
					<ul id="galaxy-find" role="listbox" class="absolute right-0 left-0 z-50 mt-1 max-h-96 overflow-y-auto rounded-xl border border-border bg-popover py-1 shadow-md">
						{#each optionGroups as group (group.why ?? 'found')}
							<li role="group" aria-labelledby={group.why && `galaxy-find-${group.why}`}>
								{#if group.why}
									<div id="galaxy-find-{group.why}" class="px-3 pt-1.5 pb-0.5 text-xs font-medium text-muted-foreground">{PICK_CAPTION[group.why]}</div>
								{/if}
								<ul role="none">
									{#each group.items as { star: s, i } (s.anime_uuid)}
										<li id="galaxy-find-{i}" role="option" aria-selected={i === findActive}>
											<button
												type="button"
												tabindex="-1"
												class="flex w-full items-center gap-2.5 px-3 py-1.5 text-left text-sm text-popover-foreground hover:bg-accent hover:text-accent-foreground {i === findActive ? 'bg-accent text-accent-foreground' : ''}"
												onmousedown={(e) => (e.preventDefault(), choose(s))}
												onmouseenter={() => (findActive = i)}
											>
												{@render cover(s, 'h-9 w-6', false)}
												<span class="min-w-0 flex-1 truncate" title={title(s)}>{title(s)}</span>
												{#if s.year}<span class="shrink-0 text-xs text-muted-foreground tabular-nums">{s.year}</span>{/if}
											</button>
										</li>
									{/each}
								</ul>
							</li>
						{/each}
					</ul>
				{/if}
			</div>
		</div>

		{#if rankFailed}
			<p class="text-xs text-white/70">The ranking could not be loaded.</p>
		{:else if fetchSort && !ranks}
			<p class="text-xs text-white/70">Loading the ranking…</p>
		{/if}
		{#if litFailed}
			<p class="text-xs text-white/70">The filters could not be applied to the map.</p>
		{:else if lit}
			<p class="inline-flex items-center gap-1.5 text-xs text-white/70">
				{litCount} anime match the filters; the rest are greyed out {@render dot(NO_VALUE)}
			</p>
		{/if}

		<div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-white/70">
			{#if colour === 'sector'}
				<span>Colour only tells neighbouring sectors apart. Faded stars sit between regions; hollow ones joined after the map was fitted.</span>
			{:else if colour === 'mine'}
				<span class="inline-flex items-center gap-1.5">{@render dot(blankColour(colour, lit != null))} Not rated {mineCounts.none}</span>
				<span class="inline-flex items-center gap-1.5">
					{@render dot(mineColour('some'))} In progress, on hold, dropped {mineCounts.some}
				</span>
				<span class="inline-flex items-center gap-1.5">{@render dot(mineColour('main'))} Main done {mineCounts.main}</span>
				<span class="inline-flex items-center gap-1.5">
					{@render dot(mineColour('all'), COVERAGE_STYLE.all.hairline)} All done {mineCounts.all}
				</span>
			{:else}
				{@const ends = RANK_ENDS[colour]}
				<span>{ends.low}</span>
				<span class="h-2 w-28 rounded-full" style="background:linear-gradient(90deg,{RANK_RAMP.join(',')})"></span>
				<span>{ends.high}</span>
				{#if ends.none}
					<span class="inline-flex items-center gap-1.5">{@render dot(blankColour(colour, lit != null))} {ends.none}</span>
				{/if}
			{/if}
			{#if personal(colour)}<span>Dim names: nothing rated there yet.</span>{/if}
		</div>

		<div class="gap-4 lg:grid lg:grid-cols-[minmax(0,1fr)_20rem]">
			<GalaxyMap
				{map}
				{colour}
				{ranks}
				{lit}
				states={$ratedStates}
				scores={$ratedScores}
				ownTop={$ratedTopPercents}
				{ratingStep}
				{selected}
				{group}
				neighbours={neighbours.map((n) => n.anime_uuid)}
				{hovered}
				{nameLanguage}
				names={$galaxyView.names}
				onNames={(names) => galaxyView.update((v) => ({ ...v, names }))}
				onPick={pick}
			/>

			<aside
				bind:this={panel}
				tabindex="-1"
				aria-label="What is picked on the map"
				class="mt-4 rounded-xl border border-white/10 bg-white/5 p-4 text-sm text-white outline-none lg:mt-0 lg:max-h-[70vh] lg:overflow-y-auto"
			>
				{#if current != null}
					<div class="-mt-1 mb-3 flex min-h-8 items-center gap-2">
						{#if trail.length}
							{@const previous = pickName(trail[trail.length - 1])}
							<button type="button" class="{cls.pageNavLink} min-w-0" onclick={back}>
								<ArrowLeft class="size-4 shrink-0" />
								<span class="truncate" title={previous}>{previous}</span>
							</button>
						{/if}
						<button
							type="button"
							aria-label="Close"
							class="relative ml-auto rounded-full p-1 text-white/60 hover:bg-white/10 hover:text-white {cls.hitArea}"
							onclick={close}
						>
							<X class="size-4" />
						</button>
					</div>
				{/if}
				{#if star}
					{@const href = buildDetailHref('anime', star.anime_uuid, { from: 'galaxy' })}
					{@const starTier = $ratingCoverage.get(star.anime_uuid)}
					<div class="flex gap-3">
						<a {href} class="shrink-0" tabindex="-1" aria-hidden="true">{@render cover(star, 'aspect-[2/3] w-20')}</a>
						<div class="min-w-0">
							<a {href} class="text-base leading-snug font-semibold hover:underline">{title(star)}</a>
							<!-- Its cover's marking sits in a link hidden from assistive tech, so the tier is
							     read out here. -->
							{#if starTier}<span class="sr-only">{COVERAGE_STYLE[starTier].label}</span>{/if}
							<p class="mt-1 text-white/70 tabular-nums">{starFigures(star)}</p>
							{#if star.genres.length}
								<p class="mt-1 text-xs text-white/60">
									{#each star.genres as genre, i (genre)}{#if i}{' · '}{/if}{@render genreHint(genre)}{/each}
								</p>
							{/if}
						</div>
					</div>
					<dl class="mt-4 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1.5 text-xs">
						<dt class="text-white/50">Sector</dt>
						<dd>{@render groupLink({ level: 'sector', number: star.sector })}</dd>
						{#if !sole.has(star.region)}
							<dt class="text-white/50">Region</dt>
							<dd>{@render groupLink({ level: 'region', number: star.region })}</dd>
						{/if}
					</dl>
					{#if star.between}
						<p class="mt-1.5 text-xs text-white/50">
							{sole.has(star.region) ? 'It sits at the edge of its sector: nothing in it claims it clearly.' : 'It sits between regions: none of them claims it clearly.'}
						</p>
					{/if}
					<h3 class="mt-5 {HEADING}">Nearest neighbours</h3>
					<p class="mb-1.5 text-xs text-white/50">Each with what it shares with this one.</p>
					<ol class="-mx-1.5 space-y-0.5">
						{#each neighbours as n (n.anime_uuid)}
							<li>
								<button
									type="button"
									class={ROW}
									onclick={() => pick(n.anime_uuid)}
									onmouseenter={() => (hovered = n.anime_uuid)}
									onmouseleave={() => (hovered = null)}
									onfocus={() => (hovered = n.anime_uuid)}
									onblur={() => (hovered = null)}
								>
									{@render cover(n, 'h-15 w-10')}
									<span class="min-w-0">
										<span class="block leading-snug font-medium">{title(n)}</span>
										<span class="mt-1 flex flex-wrap gap-1">
											{#each n.shared as s (`${s.kind}:${s.name}`)}
												<span class="rounded-full border border-white/15 px-1.5 py-px text-[11px] text-white/70">{SHARED_LABEL[s.kind](s)}</span>
											{/each}
										</span>
									</span>
								</button>
							</li>
						{/each}
					</ol>
				{:else if group && stats}
					<p class={HEADING}>{group.level === 'sector' ? 'Sector' : 'Region'}</p>
					<h2 class="text-base leading-snug font-semibold">{groupName(group)}</h2>
					{#if parentSector != null}
						<p class="mt-0.5 text-xs text-white/60">In {@render groupLink({ level: 'sector', number: parentSector })}</p>
					{/if}
					<dl class="mt-4 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1.5 text-xs">
						<dt class="text-white/50">Anime</dt>
						<dd class="text-white/85 tabular-nums">{[stats.count, !isGuest && `${stats.rated} rated`].filter(Boolean).join(' · ')}</dd>
						<dt class="text-white/50">Average score</dt>
						<dd class="text-white/85 tabular-nums">
							{[malScore(stats.malMean), stats.ownMean != null && `You ${formatScoreWithStep(stats.ownMean, ratingStep)}`]
								.filter(Boolean)
								.join(' · ')}
						</dd>
						<dt class="text-white/50">Genres</dt>
						<dd class="text-white/85">
							{#each stats.genres as g, i (g.name)}{#if i}{' · '}{/if}{@render genreHint(g.name)} <span class="text-white/50 tabular-nums">{Math.round(g.share * 100)}%</span>{/each}
						</dd>
					</dl>
					{#if sectorRegions.length > 1}
						<h3 class="mt-5 mb-1.5 {HEADING}">Regions</h3>
						{@render groupList('region', sectorRegions)}
					{/if}
					<h3 class="mt-5 mb-1.5 {HEADING}">Top anime</h3>
					<ol class="-mx-1.5 space-y-0.5">
						{#each stats.top as s (s.anime_uuid)}
							<li>
								<button type="button" class="{ROW} items-center" onclick={() => pick(s.anime_uuid)}>
									{@render cover(s, 'h-12 w-8')}
									<span class="min-w-0">
										<span class="block leading-snug font-medium">{title(s)}</span>
										<span class="text-xs text-white/60 tabular-nums">{starFigures(s)}</span>
									</span>
								</button>
							</li>
						{/each}
					</ol>
				{:else}
					<p class="text-white/70">Pick a star or a name on the map, or a sector below.</p>
					<h3 class="mt-4 mb-1.5 {HEADING}">Sectors</h3>
					{@render groupList('sector', sectorsBySize)}
				{/if}
			</aside>
		</div>

		{#if isAdmin}
			<div class="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-white/5 px-4 py-3 text-sm text-white/70">
				<span>Map fitted {map.fitted_at ? formatShortDate(map.fitted_at) : '—'}. A rebuild refits it from today's catalogue.</span>
				<button
					type="button"
					class="{cls.pagePill} {cls.pagePillOff}"
					onclick={() => {
						rebuildError = '';
						rebuildOpen = true;
					}}
				>
					Rebuild map
				</button>
			</div>
			<TypeToConfirmDialog
				open={rebuildOpen}
				onOpenChange={(open) => (rebuildOpen = open)}
				title="Rebuild the map"
				action="Rebuild"
				busyAction="Queueing…"
				busy={rebuilding}
				error={rebuildError}
				onConfirm={rebuild}
			>
				{#snippet description()}
					The new fit replaces the live map whole: stars move, and sectors and regions may split,
					merge or change names. Hand names carry over to the groups that keep most of their
					stars. The current layout cannot be brought back.
				{/snippet}
			</TypeToConfirmDialog>
		{/if}
	</div>
{/if}

<!-- The sheet hands back a fresh object every time; an unchanged set would re-ask and redraw. -->
<FilterSheet
	viewType="anime"
	applied={filters}
	bind:open={sheetOpen}
	onApply={(f) => JSON.stringify(f) !== JSON.stringify(filters) && galaxyView.update((v) => ({ ...v, filters: f }))}
/>
