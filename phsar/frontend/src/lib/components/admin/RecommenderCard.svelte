<script lang="ts">
	// The recommender's quality across users, from the nightly refresh's audit
	// (docs/features/recommender.md, "The audit"): drift over the refreshes the backend sends, and the
	// last one's watch-through and priors check.
	import ChevronDown from '@lucide/svelte/icons/chevron-down';
	import ChevronRight from '@lucide/svelte/icons/chevron-right';
	import * as Card from '#lib/components/ui/card/index.ts';
	import EChart from '#lib/components/EChart.svelte';
	import SegmentedControl from '#lib/components/SegmentedControl.svelte';
	import Tooltip from '#lib/components/Tooltip.svelte';
	import RecommenderWatchThrough from '#lib/components/admin/RecommenderWatchThrough.svelte';
	import RecommenderPriorsTable from '#lib/components/admin/RecommenderPriorsTable.svelte';
	import { getThemedChartColorPalette } from '#lib/utils/chartColors.ts';
	import { formatShortDate } from '#lib/utils/formatString.ts';
	import { DRIFT_GROUPS, DRIFT_METRICS, driftOption, worstTip, type DriftMetric } from '#lib/utils/recommenderAudit.ts';
	import type { AdminRecommenderOverview } from '#lib/types/api.ts';
	import * as cls from '#lib/styles/classes.ts';

	let { overview }: { overview: AdminRecommenderOverview } = $props();

	let metric = $state<DriftMetric>('turnover');
	let priorsOpen = $state(false);
	let palette = $derived(getThemedChartColorPalette());
	let colours = $derived<[string, string]>([palette[0], palette[1]]);
	let m = $derived(DRIFT_METRICS.find((d) => d.key === metric)!);
	let option = $derived(driftOption(overview.trend, metric, colours));
</script>

<Card.Root>
	<Card.Header>
		<div class="flex items-center justify-between gap-3 flex-wrap">
			<h2 class="text-lg font-semibold text-card-foreground">Recommender</h2>
			{#if overview.latest}
				<SegmentedControl
					options={DRIFT_METRICS.map((d) => ({ value: d.key, label: d.label }))}
					value={metric}
					onSelect={(v) => (metric = v)}
					ariaLabel="Drift metric"
				/>
			{/if}
		</div>
		{#if overview.latest}
			{@const n = overview.trend.length}
			{@const last = overview.trend[n - 1]}
			<p class="text-xs text-muted-foreground">
				Each nightly refresh against the ranking it replaced, over the last {n === 1 ? 'refresh' : `${n} refreshes`}.
				<a href="/admin/jobs?uuid={last.job_uuid}" class="text-primary hover:underline"
					>Latest: {formatShortDate(last.finished_at)}</a
				>
			</p>
		{/if}
	</Card.Header>
	<Card.Content class="space-y-5">
		{#if !overview.latest}
			<p class="text-sm text-muted-foreground">No audited refresh yet: this fills in after the next nightly refresh.</p>
		{:else}
			<div>
				<p class="text-xs text-muted-foreground mb-1">
					<Tooltip text={m.tip} class={cls.tooltipHint}>{m.label}</Tooltip>
				</p>
				<EChart {option} height="200px" />
				<div class="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-card-foreground/80">
					{#each DRIFT_GROUPS as g, i (g.key)}
						<span class="flex items-center gap-1.5">
							<span class="inline-block w-4 h-0.5 rounded" style="background: {colours[i]}"></span>
							<Tooltip text={g.tip} class={cls.tooltipHint}>{g.label}</Tooltip>
						</span>
					{/each}
					<span class="text-muted-foreground">
						<Tooltip text={worstTip(m)} class={cls.tooltipHint}>solid median user · dashed worst user</Tooltip>
					</span>
				</div>
			</div>

			<div class="space-y-2">
				<h3 class="text-sm font-semibold text-card-foreground">Watch-through</h3>
				<RecommenderWatchThrough watch={overview.latest.watch_through} />
			</div>

			<div>
				<button
					type="button"
					class="text-sm font-semibold text-card-foreground hover:text-primary transition flex items-center gap-1"
					aria-expanded={priorsOpen}
					onclick={() => (priorsOpen = !priorsOpen)}
				>
					{#if priorsOpen}<ChevronDown class="size-4" />{:else}<ChevronRight class="size-4" />{/if}
					Priors check
				</button>
				{#if priorsOpen}
					<div class="mt-2">
						<RecommenderPriorsTable priors={overview.latest.priors} />
					</div>
				{/if}
			</div>
		{/if}
	</Card.Content>
</Card.Root>
