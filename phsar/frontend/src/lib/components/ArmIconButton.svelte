<script lang="ts">
	// An `Arm` drawn on an icon control (frontend.md's click-to-arm tier).
	import type { LucideIcon } from '@lucide/svelte';
	import { Button } from '#lib/components/ui/button/index.ts';
	import Tooltip from '#lib/components/Tooltip.svelte';
	import Check from '@lucide/svelte/icons/check';
	import { ARMED_HINT, type Arm } from '#lib/utils/arm.svelte.ts';

	interface Props {
		arm: Arm;
		/** The row this control acts on, as `Arm` keys it. */
		key: string;
		icon: LucideIcon;
		/** What the control does, as its tooltip and accessible name ("Delete backup"). */
		label: string;
		onconfirm: () => void;
		disabled?: boolean;
		/** The idle glyph's colour, such as `text-destructive` for a trash. */
		iconClass?: string;
	}

	let { arm, key, icon: Icon, label, onconfirm, disabled = false, iconClass = '' }: Props = $props();

	let armed = $derived(arm.armed(key));
</script>

<Tooltip text={armed ? ARMED_HINT : label} keepOpenOnClick>
	{#snippet trigger(props)}
		<Button
			{...props}
			variant="ghost"
			size="sm"
			{disabled}
			onclick={(e) => arm.request(key, onconfirm, e.detail)}
			aria-label={armed ? `Confirm: ${label}` : label}
		>
			{#if armed}
				<Check class="size-4 text-destructive" />
			{:else}
				<Icon class="size-4 {iconClass}" />
			{/if}
		</Button>
	{/snippet}
</Tooltip>
