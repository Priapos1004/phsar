<script lang="ts">
	// A sort menu's list. Each option says what it orders by in place, rather than in a hover
	// tooltip, which neither touch nor arrow-key navigation would ever show; a guest's option
	// over their own data says why it is out.
	import * as Select from '#lib/components/ui/select/index.ts';
	import type { SortOption } from '#lib/utils/search.ts';

	interface Props {
		options: SortOption[];
		isGuest: boolean;
		/** What the list hangs from, its trigger's when unset. */
		anchor?: HTMLElement | null;
		align: 'start' | 'end';
	}

	let { options, isGuest, anchor, align }: Props = $props();
</script>

<!-- On a phone the cap keeps it 32px off each screen edge: the search page's gutter, so there it
     is exactly the content column. -->
<Select.Content class="w-80 max-w-[calc(100vw-4rem)]" customAnchor={anchor} {align}>
{#each options as opt (opt.value)}
	{@const guestOnly = isGuest && !!opt.guest}
	<Select.Item value={opt.value} label={opt.label} disabled={guestOnly}>
		<div class="flex flex-col">
			<span>{opt.label}</span>
			<span class="text-xs text-muted-foreground">{guestOnly ? opt.guest : opt.hint}</span>
		</div>
	</Select.Item>
{/each}
</Select.Content>
