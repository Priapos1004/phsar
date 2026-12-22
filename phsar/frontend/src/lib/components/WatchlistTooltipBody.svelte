<script lang="ts">
	// What every watchlist tooltip says, drawn once; which lines each surface passes is in
	// USER_FLOWS (5.1, 5.2, 9.2). A list's dot shows only beside another: alone, the bookmark's own
	// colour already names it. The name keeps the text colour, since a list's colour runs from
	// near-black to near-white and would vanish on the tooltip for one end or the other; the
	// dot's ring keeps a pale one visible.
	import type { ListLine } from '#lib/utils/watchlist.ts';

	interface Props {
		lists: ListLine[];
		added?: string;
		/** What a click on the control does: a muted last line. */
		action?: string;
	}

	let { lists, added, action }: Props = $props();
</script>

<div class="space-y-0.5">
	{#each lists as list, i (i)}
		<p class="flex items-baseline gap-1.5">
			{#if lists.length > 1}
				<span class="size-2 shrink-0 self-center rounded-full ring-1 ring-border" style:background={list.color} aria-hidden="true"></span>
			{/if}
			<span>{list.name}{list.detail}</span>
		</p>
	{/each}
	{#if added}<p>{added}</p>{/if}
	{#if action}<p class="text-muted-foreground">{action}</p>{/if}
</div>
