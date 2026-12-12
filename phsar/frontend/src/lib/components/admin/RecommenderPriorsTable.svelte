<script lang="ts">
	// One night's priors check, wherever the audit is shown. The explanations sit on the column
	// heads and on each factor's first row, not on every row (rules/frontend.md, "Tooltips").
	import Tooltip from '#lib/components/Tooltip.svelte';
	import { formatMultiplier } from '#lib/utils/recommendation.ts';
	import { FACTOR, PRIOR_TIPS, gapClass } from '#lib/utils/recommenderAudit.ts';
	import type { RecommenderPriorCheck, RecommenderPriors } from '#lib/types/api.ts';
	import * as cls from '#lib/styles/classes.ts';

	let { priors }: { priors: RecommenderPriors } = $props();

	type Format = (v: number | null) => string;
	const times: Format = (v) => (v == null ? '—' : formatMultiplier(v));
	const percent: Format = (v) => (v == null ? '—' : `${Math.round(v * 100)}%`);

	/** A check's figures as the table shows them. The range is one figure where the users agree to
	 *  the shown precision: a single counted user, most often. */
	function figures(check: RecommenderPriorCheck, format: Format) {
		const [min, max] = check.own ? [format(check.own.min), format(check.own.max)] : ['—', '—'];
		return {
			prior: format(check.prior),
			pooled: format(check.pooled),
			gap: gapClass(check.pooled, check.prior),
			range: min === max ? min : `${min} – ${max}`,
			users: check.users,
		};
	}

	let rows = $derived([
		...priors.classes.map((c, i) => {
			const shown = figures(c, times);
			const written = c.written.map(times).join('–');
			return {
				...shown,
				key: `${c.factor}·${c.label}`,
				// On a factor's first class only, so the table reads in groups.
				factor: priors.classes[i - 1]?.factor === c.factor ? null : (FACTOR[c.factor] ?? { label: c.factor, tip: '' }),
				label: c.label,
				// Compared as shown, so a centring that rounds away prints no second bracket.
				written: written === shown.prior ? null : written,
			};
		}),
		{ ...figures(priors.binge, percent), key: 'binge', factor: FACTOR.binge, label: 'straight on', written: null },
	]);

	const HEADS = [
		{ label: 'Prior', tip: PRIOR_TIPS.prior },
		{ label: 'Pooled', tip: PRIOR_TIPS.pooled },
		{ label: "Users' range", tip: PRIOR_TIPS.own },
		{ label: 'Users', tip: PRIOR_TIPS.users },
	];
	const cell = 'py-1.5 pr-3 text-right tabular-nums whitespace-nowrap';
</script>

<div class="overflow-x-auto">
	<table class="w-full text-sm">
		<thead>
			<tr class="text-[10px] uppercase tracking-wider text-muted-foreground">
				<th class="py-1.5 pr-3 font-medium text-left" colspan="2">Class</th>
				{#each HEADS as head (head.label)}
					<th class="py-1.5 pr-3 font-medium text-right">
						<Tooltip text={head.tip} class={cls.tooltipHint}>{head.label}</Tooltip>
					</th>
				{/each}
			</tr>
		</thead>
		<tbody>
			{#each rows as row (row.key)}
				<tr class={row.factor ? 'border-t border-border/40' : ''}>
					<td class="py-1.5 pr-3 whitespace-nowrap text-card-foreground">
						{#if row.factor}<Tooltip text={row.factor.tip} class={cls.tooltipHint}>{row.factor.label}</Tooltip>{/if}
					</td>
					<td class="py-1.5 pr-3 whitespace-nowrap text-card-foreground/80">{row.label}</td>
					<td class="{cell} text-card-foreground">
						{row.prior}{#if row.written}<span class="text-muted-foreground"> ({row.written})</span>{/if}
					</td>
					<td class="{cell} {row.gap || 'text-card-foreground'}">{row.pooled}</td>
					<td class="{cell} text-card-foreground/80">{row.range}</td>
					<td class="{cell} text-muted-foreground">{row.users}</td>
				</tr>
			{/each}
		</tbody>
	</table>
</div>
