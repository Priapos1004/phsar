<script lang="ts">
	// The recommender's dot and its tooltip, wherever an anime's place in the ranking shows: a
	// ranked anime's pie or verdict colour with its reasons; where the caller knows why an anime is
	// left out, a hollow dashed ring saying why. Hollow, never filled: a grey fill is the ranked verdict.
	import type { ComponentProps } from 'svelte';
	import Tooltip from '#lib/components/Tooltip.svelte';
	import type { NotRanked, Recommendation } from '#lib/types/api.ts';
	import * as cls from '#lib/styles/classes.ts';
	import { FAMILY_COLOUR, NOT_RANKED, TONE_CLASS, dotBackground, header, hotBadges, reasonRows } from '#lib/utils/recommendation.ts';

	interface Props {
		recommendation: Recommendation | null;
		/** Why the anime is not ranked, where `recommendation` is null. */
		notRanked?: NotRanked | null;
		side?: ComponentProps<typeof Tooltip>['side'];
		insideLink?: boolean;
		/** The trigger's classes. */
		class?: string;
		/** The dot's size, and its edge against what it sits on. */
		dotClass?: string;
	}

	let { recommendation, notRanked = null, side, insideLink = false, class: className, dotClass = '' }: Props = $props();

	let reason = $derived(
		recommendation
			? {
					dot: dotBackground(recommendation),
					header: header(recommendation),
					badges: hotBadges(recommendation),
					rows: reasonRows(recommendation),
				}
			: null,
	);
	let why = $derived(notRanked ? NOT_RANKED[notRanked] : null);
</script>

{#snippet pieces(parts: string[])}{#each parts as part, j (j)}{#if j}{' '}{/if}<span class="inline-block">{part}</span>{/each}{/snippet}

{#if reason || why}
	<Tooltip {side} {insideLink} class={className}>
		{#snippet content()}
			<div class="space-y-1">
				<!-- Why it reads hot, after the header. The badges are one group, so where the line runs
				     out they move under it together rather than splitting across two lines. -->
				<p class="flex flex-wrap items-center gap-x-1.5 gap-y-1 font-semibold">
					<span>{reason?.header ?? 'Not ranked'}</span>
					{#if reason?.badges.length}
						<span class="inline-flex flex-wrap gap-1.5">
							{#each reason.badges as badge (badge.label)}
								<span class="{cls.readyPill} {badge.class}">{badge.label}</span>
							{/each}
						</span>
					{/if}
				</p>
				{#if reason}
					<div class="grid grid-cols-[auto_auto_1fr_auto] gap-x-1.5 gap-y-1">
						{#each reason.rows as row, i (i)}
							<span class="mt-1 size-2 rounded-full" style:background={FAMILY_COLOUR[row.family]}></span>
							<span>{row.label}</span>
							<span>{@render pieces(row.text)}</span>
							<span class="text-right tabular-nums {TONE_CLASS[row.tone]}">{row.multiplier}</span>
							{#if row.timing}
								<!-- A row of its own, pulled up against its reason, so its multiplier lines up. -->
								<span class="col-start-3 -mt-1 text-muted-foreground">{@render pieces(row.timing.text)}</span>
								<span class="-mt-1 text-right tabular-nums {TONE_CLASS[row.timing.tone]}">{row.timing.multiplier}</span>
							{/if}
						{/each}
					</div>
				{:else}
					<p>{why}</p>
				{/if}
			</div>
		{/snippet}
		{#if reason}
			<span class="block rounded-full {dotClass}" style:background={reason.dot}></span>
			<span class="sr-only">
				{reason.header}{reason.badges.length ? ` (${reason.badges.map((b) => b.label).join(', ')})` : ''}:
				{reason.rows.map((r) => r.label).join(', ')}
			</span>
		{:else}
			<span class="block rounded-full border-2 border-dashed border-muted-foreground/70 {dotClass}"></span>
			<span class="sr-only">Not ranked: {why}</span>
		{/if}
	</Tooltip>
{/if}
