<script lang="ts">
	import EChart from '#lib/components/EChart.svelte';
	import { Badge } from '#lib/components/ui/badge/index.ts';
	import { scoreGaugeOption } from '#lib/utils/chartTheme.ts';
	import { percentOf } from '#lib/utils/formatString.ts';
	import * as cls from '#lib/styles/classes.ts';

	interface Props {
		avgScore: number;
		ratedCount: number;
		totalCount: number;
		droppedCount: number;
		onHoldCount: number;
		totalEpisodesWatched: number;
		totalEpisodesAvailable: number;
		// True only when every rated media has a known episode total (gates the X/Y ratio).
		episodeTotalKnown?: boolean;
	}

	let {
		avgScore,
		ratedCount,
		totalCount,
		droppedCount,
		onHoldCount,
		totalEpisodesWatched,
		totalEpisodesAvailable,
		episodeTotalKnown = true,
	}: Props = $props();

	let ratedPercent = $derived(Math.round(percentOf(ratedCount, totalCount)));
	let episodePercent = $derived(
		Math.round(percentOf(totalEpisodesWatched, totalEpisodesAvailable)),
	);
	// Show the X/Y ratio only when it's meaningful: every rated media has a known total
	// (so numerator and denominator cover the same set) and the denominator is positive.
	// An on-hold of a still-airing series (unknown total) drops the ratio — "100 / 108"
	// pits a watched count against the other media's unrelated total — leaving the bare
	// count. The ≤ guard is a defensive backstop for any legacy unclamped data.
	let showEpisodeTotal = $derived(
		episodeTotalKnown && totalEpisodesAvailable > 0 && totalEpisodesWatched <= totalEpisodesAvailable,
	);

	let gaugeOption = $derived(scoreGaugeOption(avgScore));
</script>

<div class="grid grid-cols-2 md:grid-cols-5 gap-4">
	<div class="flex flex-col items-center">
		<EChart option={gaugeOption} width="96px" height="96px" />
		<span class="text-sm text-muted-foreground -mt-2">Your Average</span>
	</div>

	<div class="flex flex-col items-center justify-center gap-2">
		<div class="text-center">
			<span class="text-2xl font-bold text-card-foreground">{ratedCount}</span>
			<span class="text-muted-foreground">/ {totalCount}</span>
		</div>
		<div class="w-full max-w-[120px] h-2 rounded-full bg-muted overflow-hidden">
			<div
				class="h-full rounded-full bg-primary transition-all duration-500"
				style="width: {ratedPercent}%"
			></div>
		</div>
		<span class="text-sm text-muted-foreground">Media Rated</span>
	</div>

	<div class="flex flex-col items-center justify-center gap-2">
		<div class="text-center">
			<span class="text-2xl font-bold text-card-foreground">{totalEpisodesWatched}</span>
			{#if showEpisodeTotal}
				<span class="text-muted-foreground">/ {totalEpisodesAvailable}</span>
			{/if}
		</div>
		{#if showEpisodeTotal}
			<div class="w-full max-w-[120px] h-2 rounded-full bg-muted overflow-hidden">
				<div
					class="h-full rounded-full bg-chart-2 transition-all duration-500"
					style="width: {episodePercent}%"
				></div>
			</div>
		{/if}
		<span class="text-sm text-muted-foreground">Episodes Watched</span>
	</div>

	<div class="flex flex-col items-center justify-center gap-2">
		<span class="text-2xl font-bold text-card-foreground">{onHoldCount}</span>
		{#if onHoldCount > 0}
			<Badge variant="secondary" class={cls.badgeOnHold}>On Hold</Badge>
		{:else}
			<span class="text-sm text-muted-foreground">On Hold</span>
		{/if}
	</div>

	<div class="flex flex-col items-center justify-center gap-2">
		<span class="text-2xl font-bold text-card-foreground">{droppedCount}</span>
		{#if droppedCount > 0}
			<Badge variant="destructive">Dropped</Badge>
		{:else}
			<span class="text-sm text-muted-foreground">Dropped</span>
		{/if}
	</div>
</div>
