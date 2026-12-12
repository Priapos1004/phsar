<script lang="ts">
	// The bookmark on the media + anime hero: its colours and, when something is listed, its
	// tooltip (`listLines`, then the action) from the entries it is given. Each hero passes only
	// its entries, so no page can word it differently.
	import HeroIconButton from '#lib/components/HeroIconButton.svelte';
	import WatchlistBookmarkIcon from '#lib/components/WatchlistBookmarkIcon.svelte';
	import WatchlistTooltipBody from '#lib/components/WatchlistTooltipBody.svelte';
	import { entriesAddedLabel, listLines, type ListedEntry } from '#lib/utils/watchlist.ts';

	interface Props {
		/** What is listed: none, one media's entry, or an anime's. */
		entries: ListedEntry[];
		/** The tooltip while nothing is listed, or for a guest. */
		tooltip: string;
		ariaLabel: string;
		onclick: () => void;
		iconClass?: string;
		/** Render visible-but-inert (restricted/guest users): the affordance shows so
		 *  they "see what's available", but clicking does nothing. */
		disabled?: boolean;
	}

	let { entries, tooltip, ariaLabel, onclick, iconClass = 'size-6', disabled = false }: Props = $props();

	let lists = $derived(listLines(entries, true));
</script>

{#snippet listed()}
	<WatchlistTooltipBody {lists} added={entriesAddedLabel(entries)} action="Click to edit" />
{/snippet}

<HeroIconButton {tooltip} tooltipContent={entries.length && !disabled ? listed : undefined} {ariaLabel} {onclick} {disabled}>
	{#snippet icon()}
		<WatchlistBookmarkIcon colors={lists.map((l) => l.color)} {iconClass} />
	{/snippet}
</HeroIconButton>
