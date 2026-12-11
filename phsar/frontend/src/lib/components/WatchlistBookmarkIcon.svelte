<script lang="ts">
	// Bookmark glyph that renders per the tag colors it's given:
	//   0 colors → muted outline (not on the watchlist)
	//   1 color  → solid fill (the media's tag, or an anime under one tag)
	//   >1 color → a gradient (an anime whose media span multiple tags), through `BOOKMARK_MASK`
	import Bookmark from '@lucide/svelte/icons/bookmark';
	import { BOOKMARK_MASK, tagGradient } from '#lib/utils/watchlist.ts';

	interface Props {
		colors: string[];
		iconClass?: string;
	}

	let { colors, iconClass = 'size-6' }: Props = $props();

	let gradient = $derived(tagGradient(colors));
</script>

{#if colors.length === 0}
	<Bookmark class="{iconClass} text-muted-foreground shrink-0" fill="none" />
{:else if colors.length === 1}
	<Bookmark class="{iconClass} shrink-0" style="color:{colors[0]}" fill="currentColor" role="img" aria-label="On watchlist" />
{:else}
	<span
		class="{iconClass} inline-block shrink-0"
		style="background:{gradient}; -webkit-mask:{BOOKMARK_MASK}; mask:{BOOKMARK_MASK};"
		role="img"
		aria-label="On watchlist (multiple lists)"
	></span>
{/if}
