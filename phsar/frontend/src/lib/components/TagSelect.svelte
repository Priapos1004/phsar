<script lang="ts">
	import X from '@lucide/svelte/icons/x';
	import { Badge } from '#lib/components/ui/badge/index.ts';
	import * as cls from '#lib/styles/classes.ts';

	interface Props {
		placeholder?: string;
		options?: string[];
		selectedItems?: string[];
		onAdd: (item: string) => void;
		onRemove: (item: string) => void;
		// Optional display mapping: the raw option/value stays in state + onAdd/onRemove
		// (so the backend still receives e.g. `side_story`), only the shown label changes.
		labelFor?: (value: string) => string;
	}

	let {
		placeholder = 'Search and add...',
		options = [],
		selectedItems = [],
		onAdd,
		onRemove,
		labelFor,
	}: Props = $props();

	const displayLabel = (value: string) => (labelFor ? labelFor(value) : value);

	let inputValue = $state('');
	let isFocused = $state(false);
	let inputEl: HTMLInputElement | undefined = $state();
	let box: HTMLElement | undefined = $state();

	const MAX_ITEMS = 5;
	let showLimitHint = $state(false);

	$effect(() => {
		if (showLimitHint) {
			const id = setTimeout(() => (showLimitHint = false), 2000);
			return () => clearTimeout(id);
		}
	});

	let isAtLimit = $derived(selectedItems.length >= MAX_ITEMS);
	let filteredOptions = $derived(
		options.filter((opt) => {
			const q = inputValue.toLowerCase();
			// Match against the raw value AND the display label so a user can type the
			// human-readable form ("alternative version") for a mapped list.
			const matches = opt.toLowerCase().includes(q) || displayLabel(opt).toLowerCase().includes(q);
			return matches && !selectedItems.includes(opt);
		})
	);

	function handleSelect(option: string) {
		if (isAtLimit) {
			showLimitHint = true;
			return;
		}
		onAdd(option);
		inputValue = '';
	}

	function handleWrapperClick() {
		isFocused = true;
		setTimeout(() => inputEl?.focus(), 0);
	}
</script>

<!-- Closes only when focus leaves the whole picker: a click on the box moves focus from
     the input to the box, inside it, and must not close the list that click opened. -->
<div
	class="relative w-full"
	onfocusout={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) isFocused = false; }}
>
	<div
		role="button"
		tabindex="0"
		bind:this={box}
		class="bg-card/80 backdrop-blur border border-input rounded-xl px-3 py-2 flex flex-wrap gap-2 items-center min-h-[48px] cursor-text"
		onclick={handleWrapperClick}
		onkeydown={(e) => (e.key === 'Enter' || e.key === ' ') && handleWrapperClick()}
	>
		<!-- A chip's ✕ hands focus to the box first, since it leaves with its chip
		     (rules/frontend.md, "A control that removes itself hands focus on first"). -->
		{#each selectedItems as item}
			{@const label = displayLabel(item)}
			<!-- max-w-full + a truncating label: a studio or an age rating can outgrow the box.
			     overflow-visible, or the badge clips the ✕'s hit area to its own 24px. -->
			<Badge variant="default" class="gap-1 text-sm h-6 max-w-full overflow-visible">
				<span class="truncate" title={label}>{label}</span>
				<button
					type="button"
					class="relative ml-1 shrink-0 hover:opacity-70 {cls.hitArea}"
					onclick={(e) => { e.stopPropagation(); box?.focus(); onRemove(item); }}
					aria-label="Remove {label}"
				>
					<X class="w-3 h-3" />
				</button>
			</Badge>
		{/each}

		<input
			bind:this={inputEl}
			type="text"
			bind:value={inputValue}
			placeholder={selectedItems.length === 0 && !inputValue ? placeholder : ''}
			class="bg-transparent text-base text-card-foreground placeholder:text-muted-foreground focus:outline-none md:text-sm"
			class:w-0={!isFocused && !inputValue && selectedItems.length > 0}
			class:min-w-[100px]={isFocused || inputValue !== '' || selectedItems.length === 0}
			onfocus={() => (isFocused = true)}
		/>

		{#if showLimitHint}
			<div class="absolute top-[-1.5rem] right-0 text-sm bg-destructive text-white px-3 py-1 rounded-lg shadow z-50">
				Max {MAX_ITEMS} items
			</div>
		{/if}
	</div>

	{#if isFocused && filteredOptions.length > 0}
		<!-- preventDefault keeps focus in the input: focused, the picked option would leave the
		     list under focus (rules/frontend.md, "A control that removes itself hands focus on first"). -->
		<div class="absolute z-50 left-0 right-0 mt-1 bg-popover border border-border rounded-xl shadow-md max-h-40 overflow-y-auto">
			{#each filteredOptions as option}
				<button
					type="button"
					class="w-full text-left px-4 py-2 text-sm text-popover-foreground hover:bg-accent hover:text-accent-foreground"
					onmousedown={(e) => { e.preventDefault(); handleSelect(option); }}
				>
					{displayLabel(option)}
				</button>
			{/each}
		</div>
	{/if}

	{#if isFocused && filteredOptions.length === 0 && inputValue}
		<div class="absolute z-50 left-0 right-0 mt-1 bg-popover border border-border rounded-xl shadow-md">
			<div class="px-4 py-2 text-sm text-muted-foreground">No options found</div>
		</div>
	{/if}
</div>
