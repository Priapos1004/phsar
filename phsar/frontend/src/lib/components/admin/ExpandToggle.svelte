<script lang="ts">
	import ChevronRight from '@lucide/svelte/icons/chevron-right';
	import ChevronDown from '@lucide/svelte/icons/chevron-down';

	interface Props {
		/** Undefined counts as closed, so a card can keep its rows' state in a sparse record. */
		open: boolean | undefined;
		label: string;
		onclick: () => void;
	}
	let { open, label, onclick }: Props = $props();
</script>

<!-- text-left: a button centers its text, which shows once a phone wraps the label. -->
<button
	type="button"
	class="text-xs text-muted-foreground hover:text-primary transition flex items-center gap-1 text-left"
	aria-expanded={!!open}
	{onclick}
>
	{#if open}<ChevronDown class="size-3 shrink-0" />{:else}<ChevronRight class="size-3 shrink-0" />{/if}
	<span>{label}</span>
</button>
