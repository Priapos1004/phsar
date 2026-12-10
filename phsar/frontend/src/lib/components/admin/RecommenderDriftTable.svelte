<script lang="ts">
	// One night's drift, on that refresh's job page: the Overview card trends the same figures.
	import Tooltip from '#lib/components/Tooltip.svelte';
	import { DRIFT_GROUPS, DRIFT_METRICS, UNKNOWN_TIP, driftCell, worstTip } from '#lib/utils/recommenderAudit.ts';
	import type { RecommenderDrift } from '#lib/types/api.ts';
	import * as cls from '#lib/styles/classes.ts';

	let { drift }: { drift: RecommenderDrift } = $props();

	const cell = 'py-1.5 pr-3 text-right tabular-nums whitespace-nowrap text-card-foreground';
</script>

<div class="overflow-x-auto">
	<table class="w-full text-sm">
		<thead>
			<tr class="text-[10px] uppercase tracking-wider text-muted-foreground">
				<th class="py-1.5 pr-3 font-medium text-left"></th>
				<th class="py-1.5 pr-3 font-medium text-right">Users</th>
				{#each DRIFT_METRICS as m (m.key)}
					<th class="py-1.5 pr-3 font-medium text-right">
						<Tooltip text="{m.tip} {worstTip(m)}" class={cls.tooltipHint}>{m.label}</Tooltip>
					</th>
				{/each}
			</tr>
		</thead>
		<tbody>
			{#each DRIFT_GROUPS as g (g.key)}
				<tr class="border-t border-border/40">
					<td class="py-1.5 pr-3 text-card-foreground">
						<Tooltip text={g.tip} class={cls.tooltipHint}>{g.label}</Tooltip>
					</td>
					<td class={cell}>{drift[g.key].users}</td>
					{#each DRIFT_METRICS as m (m.key)}
						<td class={cell}>{driftCell(drift[g.key], m.key)}</td>
					{/each}
				</tr>
			{/each}
			<tr class="border-t border-border/40">
				<td class="py-1.5 pr-3 text-card-foreground">
					<Tooltip text={UNKNOWN_TIP} class={cls.tooltipHint}>Unknown</Tooltip>
				</td>
				<td class={cell}>{drift.unknown}</td>
				<td colspan={DRIFT_METRICS.length}></td>
			</tr>
		</tbody>
	</table>
</div>
