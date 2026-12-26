<script lang="ts">
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import ArrowDown from '@lucide/svelte/icons/arrow-down';
	import ArrowUp from '@lucide/svelte/icons/arrow-up';
	import EChart from '#lib/components/EChart.svelte';
	import Tooltip from '#lib/components/Tooltip.svelte';
	import TagBarLabel from '#lib/components/TagBarLabel.svelte';
	import SegmentedControl from '#lib/components/SegmentedControl.svelte';
	import * as Select from '#lib/components/ui/select/index.ts';
	import { scoreColor, getThemedChartColorPalette } from '#lib/utils/chartColors.ts';
	import { tagMetrics, type TagDim, type TagMetric } from '#lib/utils/ratingStats.ts';
	import { chartTooltipStyle } from '#lib/utils/chartTheme.ts';
	import { ratingsFilter } from '#lib/stores/ratingsFilter.ts';
	import { searchBySource, searchByStudio } from '#lib/utils/navigation.ts';
	import { AGE_RATING_LABELS, formatDecimalDigits, formatDuration, formatSeasonFilter, glued, escapeHtml } from '#lib/utils/formatString.ts';
	import { ensureGenresLoaded } from '#lib/stores/genres.ts';
	import type { RatingScoreItem } from '#lib/types/api.ts';

	interface Props {
		items: RatingScoreItem[];
	}

	let { items }: Props = $props();

	const TOP_N = 12;
	// Row geometry shared by the HTML label column and the chart so they line up: the
	// chart's plot area is exactly ROW·n tall with TOP_PAD above and AXIS_PAD below (the
	// latter is the room the x-axis ticks need). The HTML label column uses the same
	// paddings so each label row's center matches its bar's band center. NOTE: AXIS_PAD
	// is a pixel estimate of the x-axis label band at the current 11px font — at extreme
	// browser zoom / font scaling labels and bars can drift a few px (no overlap; `truncate`
	// keeps each label one line). A fully zoom-robust fix would use ECharts' own axis
	// labels via yAxis.triggerEvent instead of this parallel DOM column.
	const ROW = 28;
	const TOP_PAD = 8;
	const AXIS_PAD = 28;

	// The bar length is the chosen metric; for the avg metric the bar COLOR is the
	// score color (reinforces the length). For other metrics that would just be a
	// patternless rainbow, so we use one themed color.
	type MetricKey = 'avg' | 'count' | 'watch' | 'weighted';
	const METRICS: { key: MetricKey; label: string; value: (t: TagMetric) => number; axisMax?: number }[] = [
		{ key: 'avg', label: 'Avg rating', value: (t) => t.avg, axisMax: 10 },
		{ key: 'count', label: 'Rated anime', value: (t) => t.count },
		{ key: 'watch', label: 'Watch time', value: (t) => t.watchSeconds },
		{ key: 'weighted', label: 'Weighted score', value: (t) => t.weighted, axisMax: 1 },
	];

	// Per-dim metadata. `format` turns a raw bucket key into its display string — the
	// buckets are keyed on the FILTER value (see TAG_DIM_KEYS), so age ratings arrive as
	// "17" and only become "R-17+" here and in the tooltip. `short` is for where that is too
	// long: the label beside the bar, whose column on a phone is about as wide as "Summer 2012",
	// and the tooltip on the narrowest phones.
	const DIMS: Record<TagDim, { label: string; singular: string; format: (tag: string) => string; short?: (tag: string) => string }> = {
		genres: { label: 'Genres', singular: 'genre', format: (t) => t },
		sources: { label: 'Source', singular: 'source', format: (t) => t },
		studios: { label: 'Studios', singular: 'studio', format: (t) => t },
		seasons: { label: 'Seasons', singular: 'season', format: formatSeasonFilter, short: (t) => (t.includes(' ') ? t : `Unknown ${t}`) },
		ageRatings: { label: 'Age', singular: 'age rating', format: (t) => AGE_RATING_LABELS[Number(t)] ?? t },
	};

	const shortLabel = (t: string) => (DIMS[dim].short ?? DIMS[dim].format)(t);

	let dim = $state<TagDim>('genres');
	let sortKey = $state<MetricKey>('avg');
	let dir = $state<'asc' | 'desc'>('desc');

	/** Where a bar label goes, per dimension — the single place that decides it.
	 * Season + age drill INTO your own ratings ("what did I rate in Fall 2025"); a
	 * studio or source asks the opposite question ("what ELSE is there") so it leaves
	 * for search, unrated only; a genre has no destination and keeps its description
	 * tooltip instead. */
	function labelAction(tag: string): (() => void) | undefined {
		if (dim === 'studios') return () => searchByStudio(tag, { rated: ['none'] });
		if (dim === 'sources') return () => searchBySource(tag, { rated: ['none'] });
		if (dim === 'genres') return undefined;
		// The other value filters are CLEARED rather than intersected: clicking a bar
		// means "show me this", not "narrow whatever was already applied".
		return () => {
			ratingsFilter.update((f) => ({
				...f,
				view: 'grid',
				genres: [],
				seasons: dim === 'seasons' ? [tag] : [],
				ageRatings: dim === 'ageRatings' ? [Number(tag)] : [],
			}));
			void goto('/ratings?tab=ratings');
		};
	}

	onMount(ensureGenresLoaded); // genre descriptions for the y-axis label tooltips

	let palette = $derived(getThemedChartColorPalette());
	let activeMetric = $derived(METRICS.find((m) => m.key === sortKey) ?? METRICS[0]);

	let allMetrics = $derived(tagMetrics(items, dim));
	// X-axis max is fixed (avg → 10, weighted → 1) or the GLOBAL max of the metric over
	// every tag — not just the shown 12 — so the scale doesn't recalibrate when the arrow
	// flips between the top 12 and the bottom 12.
	let axisMax = $derived.by(() => {
		if (activeMetric.axisMax != null) return activeMetric.axisMax;
		const m = allMetrics.reduce((mx, t) => Math.max(mx, activeMetric.value(t)), 0);
		return m || undefined; // 0 (no data) → let ECharts auto-scale
	});

	// desc = the 12 HIGHEST by the metric; asc = the 12 LOWEST — so flipping the arrow
	// changes WHICH tags appear, not just their order. `rows` is the chart's bottom-up
	// data (last element renders at the top), so the "best for the chosen direction"
	// lands on top in both cases.
	let rows = $derived.by(() => {
		const sorted = [...allMetrics].sort((a, b) => activeMetric.value(b) - activeMetric.value(a));
		return dir === 'desc' ? sorted.slice(0, TOP_N).reverse() : sorted.slice(-TOP_N);
	});
	// HTML labels render top-down, so they mirror the bottom-up chart data.
	let labels = $derived([...rows].reverse());

	function barColor(t: TagMetric): string {
		return sortKey === 'avg' ? scoreColor(t.avg) : palette[0];
	}


	let chartHeight = $derived(`${rows.length * ROW + TOP_PAD + AXIS_PAD}px`);

	let option = $derived({
		// left/right leave room for the first ("0s") and last x-tick labels, which center
		// on their ticks and would otherwise clip at the plot edges (watch-time labels are wide).
		grid: { left: 14, right: sortKey === 'watch' ? 50 : 24, top: TOP_PAD, bottom: AXIS_PAD, containLabel: false },
		tooltip: {
			...chartTooltipStyle,
			trigger: 'axis' as const,
			axisPointer: { type: 'shadow' as const },
			// Title on its own line, then the three metrics — always all three, whatever
			// the active sort. The genre description lives on the y-axis label instead.
			formatter: (params: unknown) => {
				const idx = (params as { dataIndex: number }[])[0]?.dataIndex ?? 0;
				const t = rows[idx];
				if (!t) return '';
				const title = `<span class="max-xs:hidden">${escapeHtml(DIMS[dim].format(t.tag))}</span><span class="xs:hidden">${escapeHtml(shortLabel(t.tag))}</span>`;
				// A narrow tooltip breaks between two facts, never inside one.
				const facts = [`Avg ${formatDecimalDigits(t.avg, 2)}`, `${t.count} anime`, formatDuration(t.watchSeconds)];
				return `<strong>${title}</strong><br/>${facts.map(glued).join('\u00a0· ')}`;
			},
		},
		xAxis: {
			type: 'value' as const,
			min: 0,
			max: axisMax,
			...(sortKey === 'count' ? { minInterval: 1 } : {}),
			axisLabel: {
				color: 'rgba(0,0,0,0.55)',
				fontSize: 11,
				// A phone-width chart has no room for every tick's number.
				hideOverlap: true,
				...(sortKey === 'watch' ? { formatter: (v: number) => formatDuration(v) } : {}),
			},
			splitLine: { lineStyle: { color: 'rgba(0,0,0,0.07)' } },
		},
		yAxis: {
			type: 'category' as const,
			data: rows.map((t) => t.tag),
			axisLabel: { show: false }, // rendered as HTML on the left so they can carry tooltips / links
			axisLine: { show: false },
			axisTick: { show: false },
		},
		series: [
			{
				type: 'bar' as const,
				emphasis: { disabled: true },
				barWidth: '60%',
				data: rows.map((t) => ({ value: activeMetric.value(t), itemStyle: { color: barColor(t), borderRadius: [0, 4, 4, 0] } })),
			},
		],
	});
</script>

<div class="space-y-4">
	<div class="flex flex-wrap items-center justify-between gap-3">
		<h3 class="flex items-baseline gap-2 text-sm font-semibold text-card-foreground">
			<span>Breakdown by {DIMS[dim].singular}</span>
			{#if allMetrics.length > rows.length}<span class="font-normal text-muted-foreground">Top {rows.length} of {allMetrics.length}</span>{/if}
		</h3>
		<!-- On a phone the toggle takes a line of its own and its options share it: at their
		     desktop padding the five overflow the card. -->
		<div class="max-sm:flex max-sm:w-full">
			<SegmentedControl
				size="md"
				stretchOnPhone
				ariaLabel="Breakdown dimension"
				options={(Object.keys(DIMS) as TagDim[]).map((k) => ({ value: k, label: DIMS[k].label }))}
				value={dim}
				onSelect={(v) => (dim = v)}
			/>
		</div>
	</div>

	<div class="flex flex-wrap items-center gap-2">
		<span class="text-muted-foreground text-xs uppercase tracking-wide">Sort by</span>
		<Select.Root type="single" value={sortKey} onValueChange={(v) => { if (v) sortKey = v as MetricKey; }}>
			<!-- On a phone the select takes what "Sort by" and the arrow leave, so the three
			     share one line. -->
			<Select.Trigger class="w-44 max-sm:flex-1 max-sm:min-w-0 bg-card/80 backdrop-blur border-input text-card-foreground">{activeMetric.label}</Select.Trigger>
			<Select.Content>
				{#each METRICS as m (m.key)}
					<Select.Item value={m.key}>{m.label}</Select.Item>
				{/each}
			</Select.Content>
		</Select.Root>
		<Tooltip text={dir === 'desc' ? 'Highest first (click for lowest)' : 'Lowest first (click for highest)'} keepOpenOnClick>
			{#snippet trigger(props)}
				<button
					{...props}
					class="size-9 rounded-md border border-input bg-card/80 flex items-center justify-center text-card-foreground hover:bg-muted transition-colors"
					aria-label="Toggle sort direction"
					onclick={() => (dir = dir === 'desc' ? 'asc' : 'desc')}
				>
					{#if dir === 'desc'}<ArrowDown class="size-4" />{:else}<ArrowUp class="size-4" />{/if}
				</button>
			{/snippet}
		</Tooltip>
	</div>

	{#if rows.length}
		<!-- HTML y-axis labels (left) aligned row-for-row with the chart's bars (right).
		     gap-2 + grid.left keep the labels off the bars. A fixed width, so the chart never
		     shifts when a sort or direction change swaps the names; 6rem on a phone, where
		     9rem of long names would leave too little chart to compare the bars. -->
		<div class="flex gap-2">
			<div class="shrink-0 w-24 sm:w-36" style="padding-top:{TOP_PAD}px;padding-bottom:{AXIS_PAD}px">
				{#each labels as t (t.tag)}
					<div class="flex items-center justify-end min-w-0 text-xs" style="height:{ROW}px">
						<TagBarLabel
							name={shortLabel(t.tag)}
							describeGenre={dim === 'genres'}
							onClick={labelAction(t.tag)}
						/>
					</div>
				{/each}
			</div>
			<div class="flex-1 min-w-0">
				<!-- `resetKey={dim}` because a dimension swap is an unrelated dataset: without
				     it the previous dimension's bars tween out while the new ones grow, which
				     reads as ghost bars overlaying the new set (different bar counts, unrelated
				     categories). Deliberately NOT keyed on the sort controls — re-sorting keeps
				     the bar count, so ECharts maps the data by index and tweens the lengths in
				     place, which is both ghost-free and the better affordance: you watch the
				     bars re-rank rather than rebuild. -->
				<EChart {option} height={chartHeight} resetKey={dim} />
			</div>
		</div>
	{:else}
		<p class="text-sm text-muted-foreground">No data.</p>
	{/if}
</div>
