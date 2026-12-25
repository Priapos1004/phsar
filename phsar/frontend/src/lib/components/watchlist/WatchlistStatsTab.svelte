<script lang="ts">
	import { onMount } from 'svelte';
	import * as Card from '#lib/components/ui/card/index.ts';
	import Tooltip from '#lib/components/Tooltip.svelte';
	import TagBarLabel from '#lib/components/TagBarLabel.svelte';
	import { searchBySource, searchByStudio } from '#lib/utils/navigation.ts';
	import Film from '@lucide/svelte/icons/film';
	import Layers from '@lucide/svelte/icons/layers';
	import Clock from '@lucide/svelte/icons/clock';
	import Star from '@lucide/svelte/icons/star';
	import TrendingUp from '@lucide/svelte/icons/trending-up';
	import type { TagCount, WatchlistSummary } from '#lib/utils/watchlistStats.ts';
	import { getThemedChartColorPalette } from '#lib/utils/chartColors.ts';
	import { formatDurationCompact } from '#lib/utils/formatString.ts';
	import { mainSideLabel } from '#lib/utils/relations.ts';
	import { ensureGenresLoaded } from '#lib/stores/genres.ts';
	import * as cls from '#lib/styles/classes.ts';

	// Presentational — the /watchlist page owns the /ratings/scores fetch and computes the
	// summary once (so grid <-> stats toggling doesn't refetch/recompute). This tab just
	// renders it; mounting on demand replays the bar grow-in.
	interface Props {
		summary: WatchlistSummary | null;
		loading: boolean;
		hasItems: boolean;
	}

	let { summary, loading, hasItems }: Props = $props();

	let grown = $state(false); // flips true once the summary is in so the bars grow in from 0

	onMount(() => {
		ensureGenresLoaded(); // genre descriptions for the label tooltips
	});

	// Flip `grown` one frame after the summary first appears so the width transition plays
	// 0 -> pct (works whether the summary is already present at mount or arrives later).
	$effect(() => {
		if (summary && !grown) requestAnimationFrame(() => (grown = true));
	});

	const palette = getThemedChartColorPalette();
	const barPct = (c: TagCount, max: number) => (max > 0 ? (c.count / max) * 100 : 0);

	// Bar hover: the media (not anime) main/side split + the queued runtime for that tag.
	// Format matches the app convention (e.g. ratings stats): "15 main · 15 side · 5d 5h".
	const barHover = (t: TagCount): string =>
		t.seconds > 0 ? `${mainSideLabel(t.main, t.side)} · ${formatDurationCompact(t.seconds)}` : mainSideLabel(t.main, t.side);

	// Accent hues from the themed chart palette, so the icons track the active theme.
	let tiles = $derived(
		summary
			? [
					{ label: 'Anime', value: summary.totalAnime as number | string, icon: Film, color: palette[0], hint: null as string | null },
					{ label: 'Media', value: summary.totalMedia, icon: Layers, color: palette[1], hint: null },
					{ label: 'Queued time', value: formatDurationCompact(summary.totalQueuedSeconds), icon: Clock, color: palette[2], hint: 'Total runtime of everything on your watchlist (episodes × length).' },
					{ label: 'Already rated', value: summary.alreadyRated, icon: Star, color: palette[3], hint: "Watchlisted media you've already rated." },
					{ label: 'Continuations', value: summary.continuations, icon: TrendingUp, color: palette[4], hint: "Watchlisted media whose anime you've already rated another entry of — you're mid-franchise." },
				]
			: [],
	);
</script>

{#if !hasItems}
	<div class="py-12 text-center space-y-2">
		<p class="text-white/70">Nothing on your watchlist yet.</p>
		<p class="text-white/50 text-sm">Bookmark anime and media to see your watchlist stats here.</p>
	</div>
{:else if loading}
	<div class="py-12 text-center text-white/60">Loading statistics…</div>
{:else if summary}
	{@const s = summary}
	<div class="space-y-4">
		<!-- Two columns below md, the last tile centred across both (the count is odd); from md
		     one row spread edge to edge, as the ratings Overview (RatingsStatsTab says why). -->
		<Card.Root class={cls.cardGlass}>
			<Card.Content class="grid grid-cols-2 gap-x-4 gap-y-5 md:flex md:justify-between md:px-8">
				{#each tiles as t (t.label)}
					{@const Icon = t.icon}
					<div class="flex flex-col items-center text-center max-md:last:col-span-2">
						<span class="{cls.statFigure} tabular-nums">{t.value}</span>
						<span class="inline-flex items-center gap-1.5 {cls.statLabel}">
							<Icon class="size-3.5 2xl:size-4 shrink-0" style="color:{t.color}" aria-hidden="true" />
							{#if t.hint}
								<Tooltip text={t.hint} class={cls.tooltipHint}>{t.label}</Tooltip>
							{:else}
								{t.label}
							{/if}
						</span>
					</div>
				{/each}
			</Card.Content>
		</Card.Root>

		<!-- Top genres / sources / studios — palette-colored bars that grow in. -->
		<div class="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
			{@render tagBars('Top genres', s.topGenres, 'genre')}
			{@render tagBars('Top sources', s.topSources, 'source', (name) => searchBySource(name, { watchlisted: true }))}
			{@render tagBars('Top studios', s.topStudios, 'studio', (name) => searchByStudio(name, { watchlisted: true }))}
		</div>
	</div>
{/if}

{#snippet tagBars(title: string, tags: TagCount[], kind: 'genre' | 'source' | 'studio', onSelect?: (name: string) => void)}
	<Card.Root class={cls.cardGlass}>
		<Card.Content class="space-y-3">
			<div>
				<h3 class="text-base font-semibold text-card-foreground">{title}</h3>
				<!-- Explicit metric caption: the bar length + count are the number of ANIME
				     (not media) carrying each tag; the media split is in the hover. -->
				<p class="text-xs text-muted-foreground">Anime per {kind}</p>
			</div>
			{#if tags.length === 0}
				<p class="text-sm text-muted-foreground">No {kind}s yet.</p>
			{:else}
				{@const max = tags[0].count}
				<div class="space-y-2.5">
					{#each tags as t, i (t.name)}
						<div class="flex items-center gap-3">
							<div class="w-32 shrink-0 min-w-0 flex items-center justify-start text-sm">
								<TagBarLabel
									name={t.name}
									describeGenre={kind === 'genre'}
									onClick={onSelect && (() => onSelect(t.name))}
								/>
							</div>
							<!-- Themed app Tooltip (the intentional-hint path — matches the genre label
							     tooltip in the same row): the media main/side split + queued runtime
							     behind this anime-count bar. Track styling lives on the trigger span. -->
							<Tooltip text={barHover(t)} class="flex-grow h-2.5 rounded-full bg-muted overflow-hidden">
								<span
									class="block h-full rounded-full transition-[width] duration-700 ease-out"
									style="width:{grown ? barPct(t, max) : 0}%; background:{palette[i % palette.length]}"
								></span>
							</Tooltip>
							<!-- A minimum: at a fixed width a long count would break onto a second line. -->
							<span class="min-w-8 shrink-0 text-right text-sm text-muted-foreground tabular-nums">{t.count}</span>
						</div>
					{/each}
				</div>
			{/if}
		</Card.Content>
	</Card.Root>
{/snippet}
