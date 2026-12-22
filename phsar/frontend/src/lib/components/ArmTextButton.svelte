<script lang="ts">
	// An `Arm` drawn on a text button (frontend.md's click-to-arm tier); `ArmIconButton` draws one
	// on an icon. Every state (icon and label) shares one grid cell, each centred, the inactive
	// ones invisible, so the button keeps the widest one's width and neither arming nor the
	// action's progress reflows its row.
	import type { LucideIcon } from '@lucide/svelte';
	import { Button, type ButtonSize, type ButtonVariant } from '#lib/components/ui/button/index.ts';
	import Tooltip from '#lib/components/Tooltip.svelte';
	import { ARMED_HINT, type Arm } from '#lib/utils/arm.svelte.ts';

	interface Props {
		arm: Arm;
		/** The row this control acts on, as `Arm` keys it. */
		key: string;
		icon: LucideIcon;
		label: string;
		/** Shown in place of `label` while `busy` ("Removing…"). */
		busyLabel?: string;
		busy?: boolean;
		/** The idle tooltip. Without one, only the armed hint shows. */
		hint?: string;
		onconfirm: () => void;
		disabled?: boolean;
		variant?: ButtonVariant;
		size?: ButtonSize;
		class?: string;
	}

	let {
		arm,
		key,
		icon: Icon,
		label,
		busyLabel,
		busy = false,
		hint,
		onconfirm,
		disabled = false,
		variant = 'destructive',
		size,
		class: className = '',
	}: Props = $props();

	let armed = $derived(arm.armed(key));
	let shown = $derived(armed ? 'Sure?' : busy && busyLabel ? busyLabel : label);
	let texts = $derived([label, busyLabel, 'Sure?'].filter((t): t is string => !!t));
	// A destructive button is red already; any other turns its text red once armed.
	let armedTint = $derived(armed && variant !== 'destructive' ? 'text-destructive hover:text-destructive' : '');
</script>

<Tooltip text={armed ? ARMED_HINT : hint} keepOpenOnClick>
	{#snippet trigger(props)}
		<Button
			{...props}
			{variant}
			{size}
			{disabled}
			class="{className} {armedTint}"
			onclick={(e) => arm.request(key, onconfirm, e.detail)}
		>
			<span class="grid justify-items-center">
				{#each texts as text}
					<span class="col-start-1 row-start-1 inline-flex items-center {text === shown ? '' : 'invisible'}" aria-hidden={text !== shown}>
						<Icon class="size-4 mr-1.5" />{text}
					</span>
				{/each}
			</span>
		</Button>
	{/snippet}
</Tooltip>
