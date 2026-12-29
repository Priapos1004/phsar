<script lang="ts">
	// One night's watch-through, wherever the audit is shown. Each bar is a share of the offered
	// picks.
	import Tooltip from '#lib/components/Tooltip.svelte';
	import { FAMILY_COLOUR } from '#lib/utils/recommendation.ts';
	import { FAMILY_LABEL, FAMILY_TIP, PLACE_TIP, WATCH_TIP } from '#lib/utils/recommenderAudit.ts';
	import { percentOf } from '#lib/utils/formatString.ts';
	import type { RecommendationFamily, RecommenderWatchThrough } from '#lib/types/api.ts';
	import * as cls from '#lib/styles/classes.ts';

	let { watch }: { watch: RecommenderWatchThrough } = $props();

	let groups = $derived([
		{
			title: 'Place on the row',
			tip: PLACE_TIP,
			rows: Object.entries(watch.positions).map(([label, count]) => ({ label, count, colour: 'var(--primary)' })),
		},
		{
			title: 'Heading',
			tip: FAMILY_TIP,
			rows: Object.entries(watch.families).map(([family, count]) => ({
				label: FAMILY_LABEL[family as RecommendationFamily],
				count,
				colour: FAMILY_COLOUR[family as RecommendationFamily],
			})),
		},
	]);
</script>

<div class="space-y-3">
	<p class="text-sm text-card-foreground">
		{#if watch.picks}
			<Tooltip text={WATCH_TIP} class={cls.tooltipHint}
				>{Math.round(percentOf(watch.offered, watch.picks))}% of {watch.picks} picks offered by the row</Tooltip
			>
			<span class="text-muted-foreground">· {watch.users} {watch.users === 1 ? 'user' : 'users'}</span>
		{:else}
			<Tooltip text={WATCH_TIP} class={cls.tooltipHint}>No picks</Tooltip>
			<span class="text-muted-foreground">since the users' rows were first logged.</span>
		{/if}
	</p>
	{#if watch.offered}
		<div class="grid gap-4 sm:grid-cols-2">
			{#each groups as group (group.title)}
				<div class="space-y-1.5">
					<p class="text-xs text-muted-foreground">
						<Tooltip text={group.tip} class={cls.tooltipHint}>{group.title}</Tooltip>
					</p>
					{#each group.rows as row (row.label)}
						<div class="flex items-center gap-3 text-sm">
							<div class="w-16 shrink-0 text-card-foreground/90">{row.label}</div>
							<div class="flex-1 h-2 rounded-full bg-muted/40 overflow-hidden">
								<div class="h-full" style="width: {percentOf(row.count, watch.offered)}%; background: {row.colour}"></div>
							</div>
							<div class="min-w-8 shrink-0 text-right tabular-nums text-card-foreground font-medium">{row.count}</div>
						</div>
					{/each}
				</div>
			{/each}
		</div>
	{/if}
</div>
