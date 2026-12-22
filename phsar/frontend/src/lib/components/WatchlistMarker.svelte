<script lang="ts">
	// The bookmark on a cover or card: shown only when something is listed, and saying what on
	// a hover, or on a tap that holds the card's link, as the reason dot does.
	import Tooltip from '#lib/components/Tooltip.svelte';
	import WatchlistBookmarkIcon from '#lib/components/WatchlistBookmarkIcon.svelte';
	import WatchlistTooltipBody from '#lib/components/WatchlistTooltipBody.svelte';
	import { watchlistAnimeEntries, watchlistTags } from '#lib/stores/watchlist.ts';
	import * as cls from '#lib/styles/classes.ts';
	import { entriesAddedLabel, listLines } from '#lib/utils/watchlist.ts';

	interface Props {
		grain: 'anime' | 'media';
		uuid: string;
		/** The trigger's chrome: a cover's backing square unless a card sets its own. */
		class?: string;
		iconClass?: string;
	}

	let { grain, uuid, class: className = cls.coverBookmark, iconClass = 'size-3.5 block' }: Props = $props();

	let entries = $derived.by(() => {
		if (grain === 'anime') return $watchlistAnimeEntries.get(uuid) ?? [];
		const entry = $watchlistTags.get(uuid);
		return entry ? [entry] : [];
	});
	let lists = $derived(listLines(entries, true));
</script>

{#if entries.length}
	<Tooltip insideLink class="{className} {cls.hitArea}">
		{#snippet content()}
			<WatchlistTooltipBody {lists} added={entriesAddedLabel(entries)} />
		{/snippet}
		<WatchlistBookmarkIcon colors={lists.map((l) => l.color)} {iconClass} />
	</Tooltip>
{/if}
