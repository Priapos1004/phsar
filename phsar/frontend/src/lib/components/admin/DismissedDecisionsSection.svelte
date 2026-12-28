<script lang="ts" generics="T extends { uuid: string; dismissed_at: string | null }">
	import { api, ApiError } from '#lib/api.ts';
	import ArmTextButton from '#lib/components/ArmTextButton.svelte';
	import ExpandToggle from '#lib/components/admin/ExpandToggle.svelte';
	import RotateCcw from '@lucide/svelte/icons/rotate-ccw';
	import { bumpCurationRefresh, curationRefresh, onBump } from '#lib/stores/jobs.ts';
	import { formatShortDateTime } from '#lib/utils/formatString.ts';
	import { Arm } from '#lib/utils/arm.svelte.ts';
	import type { Snippet } from 'svelte';

	interface Props {
		/** Decision kind, woven into copy (e.g. "merge" / "split"). */
		kind: string;
		/** Base path of the candidate routes. */
		basePath: string;
		/** Per-row renderer the parent card supplies. */
		row: Snippet<[T]>;
		/**
		 * Called after a successful delete so the parent can re-run detection
		 * (its Re-detect handler) — the deleted decision only resurfaces once
		 * the detector re-flags it, and this refreshes the pending list too.
		 */
		onResurfaced?: () => void | Promise<void>;
	}
	let { kind, basePath, row, onResurfaced }: Props = $props();

	$effect(() => onBump(curationRefresh, () => { if (loaded) void load(); }));

	// Lazy: the list is only fetched the first time the section is expanded so
	// the (common) pending view never pays for the dismissed history.
	let expanded = $state(false);
	let loaded = $state(false);
	let loading = $state(false);
	let items = $state<T[]>([]);
	let error = $state('');

	const resurfaceArm = new Arm();
	let deletingUuid = $state<string | null>(null);
	let deleteError = $state('');

	let resurfaceHint = $derived(
		`Delete this dismissal. The ${kind} comes back as soon as detection finds it again.`,
	);

	async function toggle() {
		expanded = !expanded;
		if (expanded && !loaded) await load();
	}

	async function load() {
		loading = true;
		error = '';
		try {
			items = await api.get<T[]>(`${basePath}/dismissed`);
			loaded = true;
		} catch (err) {
			error = err instanceof ApiError ? err.detail : 'Failed to load dismissed decisions';
		} finally {
			loading = false;
		}
	}

	async function handleDelete(uuid: string) {
		deletingUuid = uuid;
		deleteError = '';
		try {
			await api.post(`${basePath}/delete`, {}, { params: { uuid } });
			items = items.filter((it) => it.uuid !== uuid);
			// Resurface now: re-run detection so the freed candidate re-flags
			// as pending and the parent's pending list refreshes immediately,
			// rather than at some later run. The re-detect bumps too, hence the else.
			if (onResurfaced) await onResurfaced();
			else bumpCurationRefresh();
		} catch (err) {
			deleteError = err instanceof ApiError ? err.detail : 'Failed to delete decision';
		} finally {
			deletingUuid = null;
		}
	}
</script>

<div class="border-t border-border/60 pt-3 mt-3">
	<ExpandToggle open={expanded} label={`Dismissed decisions${loaded ? ` (${items.length})` : ''}`} onclick={toggle} />

	{#if expanded}
		{#if loading}
			<p class="text-xs text-muted-foreground mt-2">Loading…</p>
		{:else if error}
			<p class="text-xs text-destructive mt-2">{error}</p>
		{:else if items.length === 0}
			<p class="text-xs text-muted-foreground mt-2">No dismissed {kind} decisions.</p>
		{:else}
			{#if deleteError}
				<p class="text-xs text-destructive mt-2">{deleteError}</p>
			{/if}
			<div class="space-y-2 mt-2">
				{#each items as item (item.uuid)}
					<div class="rounded border bg-muted/20 px-3 py-2 flex items-start justify-between gap-3">
						<div class="min-w-0 space-y-1">
							{@render row(item)}
							{#if item.dismissed_at}
								<p class="text-[11px] text-muted-foreground">
									Dismissed {formatShortDateTime(item.dismissed_at)}
								</p>
							{/if}
						</div>
						<ArmTextButton
							arm={resurfaceArm}
							key={item.uuid}
							icon={RotateCcw}
							label="Resurface"
							hint={resurfaceHint}
							variant="ghost"
							size="sm"
							class="shrink-0"
							disabled={deletingUuid !== null}
							onconfirm={() => void handleDelete(item.uuid)}
						/>
					</div>
				{/each}
			</div>
		{/if}
	{/if}
</div>

