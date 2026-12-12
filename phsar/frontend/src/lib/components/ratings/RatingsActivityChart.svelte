<script lang="ts">
	import { goto } from '$app/navigation';
	import EChart from '#lib/components/EChart.svelte';
	import SegmentedControl from '#lib/components/SegmentedControl.svelte';
	import { getThemedChartColorPalette } from '#lib/utils/chartColors.ts';
	import { buildDetailHref } from '#lib/utils/navigation.ts';
	import { ratingSequence, movingAverage, cumulativeWatchTime } from '#lib/utils/ratingStats.ts';
	import { chartTooltipStyle, paddedAxisMin } from '#lib/utils/chartTheme.ts';
	import { formatDuration, formatDurationCompact, formatDecimalDigits, formatScoreWithStep, resolveTitle, escapeHtml } from '#lib/utils/formatString.ts';
	import { userSettings } from '#lib/stores/userSettings.ts';
	import type { RatingScoreItem } from '#lib/types/api.ts';

	interface Props {
		items: RatingScoreItem[];
		ratingStep: number;
	}

	let { items, ratingStep }: Props = $props();

	let palette = $derived(getThemedChartColorPalette());
	let nameLanguage = $derived($userSettings?.name_language ?? 'english');

	// ── (f) Rating trend: equidistant sequence + trailing moving average ──────
	let seq = $derived(ratingSequence(items));
	const MA_WINDOWS = [5, 10, 20, 40];
	let windowOptions = $derived(MA_WINDOWS.filter((w) => w <= seq.length));
	let maWindow = $state(10);
	// Keep the selected window valid as the dataset/options change.
	let effectiveWindow = $derived(
		windowOptions.length ? (windowOptions.includes(maWindow) ? maWindow : windowOptions[windowOptions.length - 1]) : Math.max(2, seq.length),
	);
	let ma = $derived(movingAverage(seq.map((p) => p.score), effectiveWindow));

	// Click anywhere in the plot → the media detail page of the rating the axis
	// pointer is currently on (the dotted line), not only a pixel-perfect hit on
	// the tiny scatter dot — feels far more natural. The x-axis is 1-based
	// "rating #", so snap the clicked x to the nearest index and look it up in
	// `seq`. Back link to the Statistics tab, mirroring the You-vs-MAL scatter.
	function handleTrendGridClick([xVal]: [number, number]) {
		const pt = seq[Math.round(xVal) - 1];
		if (pt) goto(buildDetailHref('media', pt.mediaUuid, { from: 'ratings-stats' }));
	}

	let trendOption = $derived({
		// bottom:44 gives the "rating #" axis name room below the tick labels instead of
		// jamming it against the chart edge (where it crowded the caption below).
		grid: { left: 32, right: 12, top: 12, bottom: 44 },
		tooltip: {
			...chartTooltipStyle,
			trigger: 'axis' as const,
			// Prepend the title (in the user's name language); keep the default colored
			// dot + series rows (Score / moving average) below it.
			formatter: (params: unknown) => {
				const arr = params as { dataIndex: number; seriesType: string; marker: string; seriesName: string; value: [number, number] }[];
				const p = seq[arr[0]?.dataIndex ?? 0];
				const head = p ? `<strong>${escapeHtml(resolveTitle(p.title, p.nameEng, p.nameJap, nameLanguage))}</strong><br/>` : '';
				const rows = arr
					.map((a) => {
						const v = Number(a.value[1]);
						// The scatter is your actual rating (step-aware precision); the line is
						// the moving average (an average, not a rating multiple → fixed 2 dp).
						const shown = a.seriesType === 'scatter' ? formatScoreWithStep(v, ratingStep) : formatDecimalDigits(v, 2);
						return `${a.marker} ${a.seriesName} ${shown}`;
					})
					.join('<br/>');
				return head + rows;
			},
		},
		xAxis: {
			type: 'value' as const,
			name: 'rating #',
			nameLocation: 'middle' as const,
			nameGap: 20,
			min: 1,
			max: Math.max(1, seq.length),
			axisLabel: { color: 'rgba(0,0,0,0.55)', fontSize: 11 },
			splitLine: { show: false },
		},
		yAxis: {
			type: 'value' as const,
			min: 0,
			max: 10,
			axisLabel: { color: 'rgba(0,0,0,0.55)', fontSize: 11 },
			splitLine: { lineStyle: { color: 'rgba(0,0,0,0.07)' } },
		},
		series: [
			{
				name: 'Score',
				type: 'scatter' as const,
				emphasis: { disabled: true },
				symbolSize: 5,
				itemStyle: { color: palette[0], opacity: 0.3 },
				cursor: 'pointer', // points link to the media detail page
				data: seq.map((p) => [p.index, p.score]),
				z: 2,
			},
			{
				name: `${effectiveWindow}-rating average`,
				type: 'line' as const,
				emphasis: { disabled: true },
				showSymbol: false,
				smooth: true,
				lineStyle: { color: palette[3], width: 2.5 },
				data: ma.map((v, i) => [i + 1, Number(v.toFixed(2))]),
				z: 3,
			},
		],
	});

	// ── (g) Cumulative watch time over when you rated ─────────────────────────
	const RANGES = [
		{ key: '1m', label: '1 month' },
		{ key: '3m', label: '3 months' },
		{ key: 'all', label: 'All' },
	] as const;
	let range = $state<'all' | '3m' | '1m'>('1m');

	function cutoffISO(r: 'all' | '3m' | '1m'): string | undefined {
		if (r === 'all') return undefined;
		const d = new Date();
		d.setMonth(d.getMonth() - (r === '3m' ? 3 : 1));
		return d.toISOString();
	}

	let cumulative = $derived(cumulativeWatchTime(items, cutoffISO(range)));
	// Extend the line flat from the last rating to "now" — nothing was watched
	// since, so the plateau is truthful and the line doesn't end abruptly mid-axis
	// on the last rating's date. Same series (no separate projection): if the last
	// rating was today, `now` ≈ the last point and it just keeps its vertical step.
	let cumData = $derived.by(() => {
		const pts: [number, number][] = cumulative.map((p) => [new Date(p.date).getTime(), p.seconds]);
		if (pts.length) {
			const [lastT, lastV] = pts[pts.length - 1];
			const now = Date.now();
			if (now > lastT) pts.push([now, lastV]);
		}
		return pts;
	});
	let cumOption = $derived({
		// containLabel lets ECharts reserve the y-label width automatically, so a
		// wide "153d 4h" tick (>99 days) isn't clipped by a fixed left gutter.
		grid: { left: 8, right: 12, top: 12, bottom: 28, containLabel: true },
		tooltip: {
			...chartTooltipStyle,
			trigger: 'axis' as const,
			valueFormatter: (v: unknown) => formatDuration(Number(v)),
		},
		xAxis: {
			type: 'time' as const,
			axisLabel: { color: 'rgba(0,0,0,0.55)', fontSize: 10 },
			axisLine: { lineStyle: { color: 'rgba(0,0,0,0.15)' } },
		},
		yAxis: {
			type: 'value' as const,
			// A cumulative total barely moves inside a short window, so an axis anchored
			// at 0 flattens the line against the top of the plot — scale to the span
			// that's actually shown instead. `max` stays on auto so it still lands on a
			// round tick. See paddedAxisMin for the degenerate windows it guards.
			min: paddedAxisMin,
			// Compact d/h/m label so the ticks fit (full duration is in the tooltip).
			axisLabel: { color: 'rgba(0,0,0,0.55)', fontSize: 11, formatter: (v: number) => formatDurationCompact(v) },
			splitLine: { lineStyle: { color: 'rgba(0,0,0,0.07)' } },
		},
		series: [
			{
				type: 'line' as const,
				emphasis: { disabled: true },
				showSymbol: false,
				step: 'end' as const,
				lineStyle: { color: palette[1], width: 2 },
				areaStyle: { color: palette[1], opacity: 0.12 },
				data: cumData,
			},
		],
	});
</script>

<div class="space-y-6">
	<!-- (f) Rating trend -->
	<div>
		<!-- flex-wrap: the toggle drops under its heading when the two don't fit (a phone),
		     rather than squeezing the heading onto two lines. -->
		<div class="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 mb-1">
			<p class="text-sm font-medium text-card-foreground">Score trend (in rating order)</p>
			{#if windowOptions.length > 1}
				<SegmentedControl
					ariaLabel="Moving-average window"
					options={windowOptions.map((w) => ({ value: w, label: String(w) }))}
					value={effectiveWindow}
					onSelect={(v) => (maWindow = v)}
				/>
			{/if}
		</div>
		{#if seq.length >= 2}
			<EChart option={trendOption} height="240px" onGridClick={handleTrendGridClick} />
			<p class="text-[11px] text-muted-foreground mt-3">
				Each point is one of your ratings, oldest to newest; the line is a {effectiveWindow}-rating moving average — a downward slope means you've been rating things lower lately.
			</p>
		{:else}
			<p class="text-sm text-muted-foreground">Rate a few more titles to see your trend.</p>
		{/if}
	</div>

	<!-- (g) Cumulative watch time -->
	<div>
		<div class="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 mb-1">
			<p class="text-sm font-medium text-card-foreground">Cumulative watch time</p>
			<SegmentedControl
				ariaLabel="Time range"
				options={RANGES.map((r) => ({ value: r.key, label: r.label }))}
				value={range}
				onSelect={(v) => (range = v)}
			/>
		</div>
		{#if cumulative.length}
			<EChart option={cumOption} height="220px" />
		{:else}
			<p class="text-sm text-muted-foreground">No completed titles with known episode counts in this range.</p>
		{/if}
	</div>
</div>
