<script lang="ts">
	import * as Card from '#lib/components/ui/card/index.ts';
	import Tooltip from '#lib/components/Tooltip.svelte';
	import { formatNumber, percentOf } from '#lib/utils/formatString.ts';
	import type { AdminSweepTierBreakdown } from '#lib/types/api.ts';
	import * as cls from '#lib/styles/classes.ts';

	interface Props {
		animeTiers: AdminSweepTierBreakdown;
		mediaTiers: AdminSweepTierBreakdown;
		/** In media: the sweep's settled nightly load, and its cap. */
		perNight: number;
		cap: number;
	}
	let { animeTiers, mediaTiers, perNight, cap }: Props = $props();

	// Refresh selection happens at media level, but the cadence-membership view is
	// worth having at both grains — anime answers "where does each umbrella sit"
	// and media "which rows actually drive nightly refresh". Anime is the default
	// because it is the coarser, more orienting read. Membership, not due-ness:
	// each count is where a row *sits* in the cycle, a stable trait, so rows don't
	// empty themselves the moment a nightly sweep refreshes their members.
	let mode = $state<'anime' | 'media'>('anime');
	let tiers = $derived(mode === 'anime' ? animeTiers : mediaTiers);

	// Per-check breakdown of the stabilizing bucket, sorted by check count.
	// The backend zero-fills keys 0..threshold-1, so the count of keys IS the
	// stabilize threshold — derive it here rather than hardcoding 3, so the
	// card tracks any future retune of SWEEP_STABILIZE_THRESHOLD.
	let stabilizingBreakdown = $derived(
		Object.entries(tiers.stabilizing_by_check ?? {})
			.map(([k, count]) => ({ n: Number(k), count }))
			.sort((a, b) => a.n - b.n),
	);
	let stabilizeThreshold = $derived(stabilizingBreakdown.length);

	// Display buckets map 1:1 to the backend's mutually-exclusive cycle-membership
	// tiers (priority cascade). The stabilizing tier renders the per-check sub-rows
	// below. Tooltips paraphrase each predicate; the stabilize (< threshold sweeps)
	// and long-cycle (90/180-day) borders are shared by both grains.
	//
	// These are NOT the due-ness tiers in docs/features/jobs.md, which answer
	// "what does tonight's sweep pick up" and deliberately treat the long tail
	// as a per-row window rather than a tier. Cycle *membership* is a stable
	// trait, which is what makes these counts hold still between sweeps.
	//
	// `total` below sums this array alone while the header claims the buckets sum
	// to the catalogue, so omitting a tier would understate the catalogue and
	// renormalise every bar — consistently, and therefore invisibly. `TierKey` is
	// derived from `AdminSweepTierBreakdown` and checked for exhaustiveness below.
	// That mirror is hand-maintained against the Pydantic schema, so this catches
	// the likely half — a tier added to the mirror but not rendered here. A tier
	// that never reaches the mirror is still invisible.
	type TierKey = Exclude<keyof AdminSweepTierBreakdown, 'stabilizing_by_check'>;
	// `satisfies` rather than a type annotation: it type-checks each row while
	// keeping `key` narrowed to its literal, which is what the check below reads.
	// Under an annotation the Exclude collapses to `never` and passes vacuously.
	const ROWS = [
		{
			key: 'airing_now',
			label: 'Airing now',
			color: 'bg-emerald-500',
			tooltip: (m) =>
				m === 'anime'
					? 'Has at least one currently-airing media. Refreshed every nightly sweep.'
					: 'This media is currently airing. Refreshed every nightly sweep.',
		},
		{
			key: 'stabilizing',
			label: 'Stabilizing',
			color: 'bg-amber-500',
			tooltip: (m) =>
				m === 'anime'
					? `Has a media still in its first ${stabilizeThreshold} sweeps; bucketed below by its least-stabilized member.`
					: `In the first ${stabilizeThreshold} sweeps of its lifecycle (stable_check_count < ${stabilizeThreshold}).`,
		},
		{
			key: 'weekly_cycle',
			label: 'Weekly cycle',
			color: 'bg-sky-500',
			tooltip: (m) =>
				m === 'anime'
					? 'Has a media dated no earlier than 3 years back that is a main entry, or still unaired past its premiere date — on the weekly refresh cadence.'
					: 'Dated no earlier than 3 years back, and a main entry or still unaired past its premiere date — on the weekly refresh cadence.',
		},
		{
			key: 'long_cycle',
			label: '90-day cycle',
			color: 'bg-indigo-500',
			// Terminal bucket, so undated media land here: the slower archival net
			// isn't one to apply on a guessed premiere.
			tooltip: (m) =>
				m === 'anime'
					? 'Stable + not airing + nothing on the weekly cycle, and not archival (premiered within the last decade, or undated) — its media resurface only on the 90-day safety net.'
					: 'Stable + not airing + not on the weekly cycle, and not archival (premiered within the last decade, or undated) — refreshed only on the 90-day safety net.',
		},
		{
			key: 'archival_cycle',
			label: '180-day cycle',
			color: 'bg-violet-500',
			tooltip: (m) =>
				m === 'anime'
					? 'Every media premiered over a decade ago — MAL metadata has effectively frozen, so the whole franchise sits on the slower 180-day net.'
					: 'Premiered over a decade ago — MAL metadata has effectively frozen, so it sits on the slower 180-day net.',
		},
	] satisfies {
		key: TierKey;
		label: string;
		color: string;
		tooltip: (mode: 'anime' | 'media') => string;
	}[];

	// Fails to compile if the backend grows a tier `ROWS` does not render: the
	// Exclude is then a non-empty union, which cannot satisfy `extends never`.
	type AssertNoTierMissing<T extends never> = T;
	type _AllTiersRendered = AssertNoTierMissing<Exclude<TierKey, (typeof ROWS)[number]['key']>>;

	let total = $derived(ROWS.reduce((acc, row) => acc + (tiers[row.key] ?? 0), 0));

	// Shared by the tier rows and the stabilizing sub-rows. Below sm the bar would get ~20px
	// beside a 160px name, so it goes and the name takes the width.
	const nameCol = 'flex-1 sm:flex-none sm:w-40 shrink-0';
	const barTrack = 'hidden sm:block flex-1 h-2 rounded-full bg-muted/40 overflow-hidden';
</script>

<Card.Root>
	<Card.Header>
		<div class="flex items-center justify-between gap-3 flex-wrap">
			<h2 class="text-lg font-semibold text-card-foreground">Sweep tiers</h2>
			<div class="flex gap-1">
				{#each [{ key: 'anime', label: 'Anime' }, { key: 'media', label: 'Media' }] as opt (opt.key)}
					<button
						type="button"
						class="px-2 py-1 rounded-full text-xs border transition-colors {mode === opt.key
							? 'border-primary bg-primary/15 text-primary'
							: 'border-border text-muted-foreground hover:bg-muted/30'}"
						onclick={() => (mode = opt.key as 'anime' | 'media')}
					>
						{opt.label}
					</button>
				{/each}
			</div>
		</div>
		<p class="text-xs text-muted-foreground">
			Where every {mode} currently sits in the update-sweep cycle.
			Buckets are mutually exclusive — sum equals {mode} total ({formatNumber(total)}).
		</p>
		<!-- In media whichever grain is shown: the cap counts media. -->
		<p class="text-xs {perNight > cap ? 'text-destructive' : 'text-muted-foreground'}">
			≈ <Tooltip
				text="Each settled media bucket over its cadence — airing every night, weekly ÷ 7, 90-day ÷ 90, 180-day ÷ 180. In brackets, the stabilizing media, also refreshed every night until they settle: a burst after new media arrive, so it doesn't count toward the cap warning."
				class={cls.tooltipHint}>{formatNumber(perNight)} (+ {formatNumber(mediaTiers.stabilizing)} stabilizing) media refreshed per night</Tooltip
			> on average · cap {formatNumber(cap)}
		</p>
	</Card.Header>
	<Card.Content>
		<div class="space-y-2">
			{#each ROWS as row (row.key)}
				{@const count = tiers[row.key] ?? 0}
				{@const share = percentOf(count, total)}
				<!-- The tooltip hangs off the name, so its arrow points at what it explains. -->
				<div class="flex items-center gap-3 text-sm">
					<div class="{nameCol} text-card-foreground/90">
						<Tooltip text={row.tooltip(mode)} class={cls.tooltipHint}>{row.label}</Tooltip>
					</div>
					<div class={barTrack}>
						<div class="h-full {row.color}" style="width: {share}%"></div>
					</div>
					<div class="w-14 shrink-0 text-right tabular-nums text-card-foreground font-medium">
						{formatNumber(count)}
					</div>
					<div class="w-12 shrink-0 text-right tabular-nums text-xs text-muted-foreground">
						{share.toFixed(1)}%
					</div>
				</div>
				{#if row.key === 'stabilizing'}
					<!-- Per-check pipeline: how far each stabilizing row has progressed
					     toward graduating. Bars share the parent's share-of-total scale
					     (so they decompose the Stabilizing bar) with opacity ramping by
					     check count. No % column on sub-rows: the exact counts sum to the
					     Stabilizing total, and a second set of independently-rounded
					     percentages would only fail to reconcile by ±0.1. -->
					{#each stabilizingBreakdown as sub (sub.n)}
						{@const subShare = percentOf(sub.count, total)}
						{@const subTip =
							mode === 'anime'
								? `Anime whose least-stabilized media has had ${sub.n} of ${stabilizeThreshold} stabilizing sweeps.`
								: `Media that has had ${sub.n} of ${stabilizeThreshold} stabilizing sweeps (stable_check_count = ${sub.n}).`}
						<div class="flex items-center gap-3 text-sm">
							<div class="{nameCol} pl-5 text-xs text-card-foreground/60">
								└ <Tooltip text={subTip} class={cls.tooltipHint}>{sub.n} {sub.n === 1 ? 'check' : 'checks'}</Tooltip>
							</div>
							<div class={barTrack}>
								<div
									class="h-full bg-amber-400"
									style="width: {subShare}%; opacity: {stabilizeThreshold > 1
										? 0.5 + (0.5 * sub.n) / (stabilizeThreshold - 1)
										: 1}"
								></div>
							</div>
							<div class="w-14 shrink-0 text-right tabular-nums text-card-foreground/80 text-xs">
								{formatNumber(sub.count)}
							</div>
							<!-- spacer keeps the count column aligned with the tier rows' % column -->
							<div class="w-12 shrink-0"></div>
						</div>
					{/each}
				{/if}
			{/each}
		</div>
	</Card.Content>
</Card.Root>
