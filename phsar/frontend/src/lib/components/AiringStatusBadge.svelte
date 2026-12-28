<script lang="ts">
	// The airing status badge both detail heroes show, the whole cascade in one component so the
	// pair stays one badge. The "until" is the most relevant end MAL gives (`airingUntil`), so
	// while a media airs without one, or several air at once, a tooltip gives each airing media's
	// finale as far as it can be said (`describeFinale`), under its title.
	import Tooltip from '#lib/components/Tooltip.svelte';
	import * as cls from '#lib/styles/classes.ts';
	import { userSettings } from '#lib/stores/userSettings.ts';
	import { airingStatusParts, airingTip, airingUntil, describeFinale, resolveTitle, type FinaleMedia } from '#lib/utils/formatString.ts';

	interface Props {
		status: string;
		/** Announced content beyond what has aired: the anime grain's qualifier. */
		hasUpcoming?: boolean;
		/** The media the status speaks for: the anime's, or the media itself. */
		media: (FinaleMedia & {
			airing_status: string;
			relation_type: string;
			title: string;
			name_eng: string | null;
			name_jap: string | null;
		})[];
	}

	let { status, hasUpcoming = false, media }: Props = $props();

	let parts = $derived(airingStatusParts(status, hasUpcoming, airingUntil(media)));
	let nameLanguage = $derived($userSettings?.name_language ?? 'english');
	let finales = $derived(
		airingTip(media).map((m) => ({
			title: resolveTitle(m.title, m.name_eng, m.name_jap, nameLanguage),
			...describeFinale(m),
		})),
	);
	let tip = $derived(finales.length > 0);
</script>

{#snippet airingBadge()}
	<!-- The qualifier is its own item so a wrap moves it whole, landing the break before the `+`
	     rather than inside the phrase. -->
	<span class="inline-flex flex-wrap items-center gap-x-1.5 gap-y-0.5 font-semibold {cls.heroBadge} {cls.airingBadge.airing}">
		<span class="w-2 h-2 rounded-full bg-green-500 animate-pulse"></span>
		<span class={tip ? cls.tooltipHint : undefined}>{parts.main}</span>
		{#if parts.upcoming}
			<span class="whitespace-nowrap">{parts.upcoming}</span>
		{/if}
	</span>
{/snippet}

{#if parts.tone !== 'airing'}
	<span class="inline-block {cls.heroBadge} {parts.tone === 'finished' ? 'font-medium' : 'font-semibold'} {cls.airingBadge[parts.tone]}">{parts.main}</span>
{:else if tip}
	<Tooltip>
		{#snippet content()}
			<!-- The title on a line of its own: a title can carry its own colon. -->
			<div class="space-y-1.5">
				{#each finales as f, i (i)}
					<div>
						<p class="font-semibold">{f.title}</p>
						<p>{f.text}</p>
					</div>
				{/each}
				{#if finales.some((f) => f.estimated)}
					<p class="opacity-80">An estimate counts a week per episode from the premiere.</p>
				{/if}
			</div>
		{/snippet}
		{@render airingBadge()}
	</Tooltip>
{:else}
	{@render airingBadge()}
{/if}
