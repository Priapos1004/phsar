<script lang="ts">
	import { Button } from '#lib/components/ui/button/index.ts';
	import * as Card from '#lib/components/ui/card/index.ts';
	import { Badge } from '#lib/components/ui/badge/index.ts';
	import { Label } from '#lib/components/ui/label/index.ts';
	import { Checkbox } from '#lib/components/ui/checkbox/index.ts';
	import Tooltip from '#lib/components/Tooltip.svelte';
	import TypeToConfirmDialog from '#lib/components/TypeToConfirmDialog.svelte';
	import DismissedDecisionsSection from '#lib/components/admin/DismissedDecisionsSection.svelte';
	import Trash from '@lucide/svelte/icons/trash';
	import X from '@lucide/svelte/icons/x';
	import RefreshCw from '@lucide/svelte/icons/refresh-cw';
	import Search from '@lucide/svelte/icons/search';
	import TriangleExclamationPoint from '@lucide/svelte/icons/triangle-exclamation-point';
	import { buildDetailHref } from '#lib/utils/navigation.ts';
	import { formatMediaType, formatShortDate, resolveTitle } from '#lib/utils/formatString.ts';
	import { userSettings } from '#lib/stores/userSettings.ts';
	import type { DeleteCandidateListItem } from '#lib/types/api.ts';
	import { confirmClick } from '#lib/utils/arm.svelte.ts';
	import { CurationQueue } from '#lib/utils/curationQueue.svelte.ts';

	let nameLanguage = $derived($userSettings?.name_language ?? 'english');

	const queue = new CurationQueue<DeleteCandidateListItem>('delete');
	let confirmDismissUuid = $state<string | null>(null);

	// Removal is the one action behind the username dialog rather than an
	// inline confirm: it deletes catalogue rows and the user data cascading off
	// them, with no undo short of a backup restore — the same severity as the
	// restore itself, so the same gate.
	let removeUuid = $state<string | null>(null);
	let removeBlacklist = $state(false);
	let removeError = $state('');

	// Null once the row leaves the queue, deleted here or withdrawn elsewhere, which closes the dialog.
	let removeTarget = $derived(queue.rows.find((c) => c.uuid === removeUuid) ?? null);
	let removing = $derived(removeUuid !== null && queue.busyUuid === removeUuid);

	function openRemove(c: DeleteCandidateListItem) {
		removeUuid = c.uuid;
		// Default OFF, because the two mistakes cost very different amounts.
		// Forgetting to tick it means the entry comes back on some later sweep
		// and you delete it again — a minute of work. Ticking it when you
		// shouldn't have means the entry can never return, and there is no UI to
		// undo a blacklist.
		removeBlacklist = false;
		removeError = '';
	}

	async function handleRemove(confirm: string) {
		const uuid = removeUuid;
		if (!uuid) return;
		removeError = '';
		const answer = await queue.decide(uuid, 'remove', { confirm, blacklist: removeBlacklist });
		// The dialog can have been closed meanwhile, and opened for another row.
		if (answer === null && removeUuid === uuid) removeError = queue.error;
	}

	/** Why the detector flagged this row, in the admin's terms. */
	function reasonLine(c: DeleteCandidateListItem): string {
		if (c.detected_by === 'sweep_404') {
			return `Gone from MAL · ${formatShortDate(c.created_at)}`;
		}
		if (c.detected_by === 'low_signal') {
			const votes = c.scored_by ?? 0;
			return `No MAL score · ${votes} vote${votes === 1 ? '' : 's'}`;
		}
		return c.detected_by;
	}

	/** Franchise context — the single most important input to the decision.
	 *  Removing a dead entry from a 78-media franchise is routine; removing the
	 *  only media of an anime deletes the anime with it. */
	function scopeLine(c: DeleteCandidateListItem): string {
		if (c.anime_title === null) return 'Media already removed';
		if (c.anime_media_count <= 1) return 'Standalone — deletes the anime too';
		return `1 of ${c.anime_media_count} in ${c.anime_title}`;
	}

	/** What users lose if this media goes — empty when nothing references it, so
	 *  callers test the string instead of carrying a second predicate. */
	function userDataLine(c: DeleteCandidateListItem): string {
		const parts: string[] = [];
		if (c.rating_count > 0)
			parts.push(`${c.rating_count} rating${c.rating_count === 1 ? '' : 's'}`);
		if (c.watchlist_count > 0)
			parts.push(`${c.watchlist_count} watchlist entr${c.watchlist_count === 1 ? 'y' : 'ies'}`);
		return parts.join(' · ');
	}
</script>

<Card.Root>
	<Card.Header>
		<div class="flex items-center justify-between">
			<h2 class="text-lg font-semibold text-card-foreground">
				Delete Candidates ({queue.rows.length})
			</h2>
			<div class="flex items-center gap-1">
				<Tooltip text="Re-run low-signal detection across the catalog (useful after restoring a backup)">
					{#snippet trigger(props)}
						<Button
							{...props}
							variant="ghost"
							size="sm"
							onclick={() => queue.redetect()}
							disabled={queue.busy}
							aria-label="Re-run delete detection"
						>
							<Search class="size-4 {queue.redetecting ? 'animate-pulse' : ''}" />
						</Button>
					{/snippet}
				</Tooltip>
				<Tooltip text="Refresh">
					{#snippet trigger(props)}
						<Button
							{...props}
							variant="ghost"
							size="sm"
							onclick={() => queue.load()}
							disabled={queue.busy}
							aria-label="Refresh"
						>
							<RefreshCw class="size-4 {queue.refreshing ? 'animate-spin' : ''}" />
						</Button>
					{/snippet}
				</Tooltip>
			</div>
		</div>
		<p class="text-xs text-muted-foreground">
			Entries MAL deleted upstream, and standalone entries that never gained MAL traction.
			Nothing is removed automatically — a MAL outage would otherwise strip the catalog.
		</p>
		{#if queue.info}
			<p class="text-xs text-primary mt-1">{queue.info}</p>
		{/if}
	</Card.Header>
	<Card.Content>
		{#if queue.error}
			<p class="text-destructive text-sm mb-3">{queue.error}</p>
		{/if}

		{#if queue.loading}
			<p class="text-muted-foreground text-sm">Loading…</p>
		{:else if queue.rows.length === 0}
			<p class="text-muted-foreground text-sm">No pending delete candidates.</p>
		{:else}
			<div class="space-y-3">
				{#each queue.rows as c (c.uuid)}
					{@const userData = userDataLine(c)}
					<div class="rounded-lg border bg-muted/30 px-4 py-3 space-y-3">
						<div class="flex items-center gap-2 flex-wrap text-xs">
							<Badge class="bg-primary/10 text-primary">{reasonLine(c)}</Badge>
							{#if c.media_type}
								<span class="text-muted-foreground">{formatMediaType(c.media_type)}</span>
							{/if}
							<span class="text-muted-foreground font-mono">mal_id={c.mal_id}</span>
						</div>

						<div class="rounded border bg-card px-3 py-2 space-y-1 min-w-0">
							{#if c.media_uuid}
								<a
									href={buildDetailHref('media', c.media_uuid, { from: 'curation' })}
									class="text-sm font-medium text-card-foreground hover:text-primary transition block"
								>
									{resolveTitle(c.title, c.name_eng, c.name_jap, nameLanguage)}
								</a>
							{:else}
								<p class="text-sm font-medium text-card-foreground">
									{resolveTitle(c.title, c.name_eng, c.name_jap, nameLanguage)}
								</p>
							{/if}
							<p class="text-xs text-muted-foreground">{scopeLine(c)}</p>
							{#if userData}
								<p class="text-xs font-medium text-amber-400 flex items-center gap-1">
									<TriangleExclamationPoint class="size-3 shrink-0" />
									Deleting destroys {userData}
								</p>
							{/if}
						</div>

						<div class="flex justify-end gap-2 pt-1">
							{#if confirmDismissUuid === c.uuid}
								<Button
									variant="secondary"
									size="sm"
									onclick={() => (confirmDismissUuid = null)}
									disabled={queue.busyUuid === c.uuid}>Cancel</Button
								>
								<Button
									size="sm"
									onclick={confirmClick(() => void queue.decide(c.uuid, 'dismiss'))}
									disabled={queue.busyUuid === c.uuid}
								>
									{queue.busyUuid === c.uuid ? 'Keeping…' : 'Confirm keep'}
								</Button>
							{:else}
								<Tooltip text="Keep it — not a removal candidate">
									{#snippet trigger(props)}
										<Button
											{...props}
											variant="ghost"
											size="sm"
											onclick={() => (confirmDismissUuid = c.uuid)}
										>
											<X class="size-4 mr-1" /> Keep
										</Button>
									{/snippet}
								</Tooltip>
								<Tooltip text="Delete this media from the catalog">
									{#snippet trigger(props)}
										<Button
											{...props}
											variant="destructive"
											size="sm"
											onclick={() => openRemove(c)}
										>
											<Trash class="size-4 mr-1" /> Delete
										</Button>
									{/snippet}
								</Tooltip>
							{/if}
						</div>
					</div>
				{/each}
			</div>
		{/if}

		<!-- No onResurfaced: the backend re-detects as it deletes the decision, and the
		     section's bump reloads the list. -->
		<DismissedDecisionsSection
			kind="delete"
			basePath={queue.path}
		>
			{#snippet row(item: DeleteCandidateListItem)}
				<div class="min-w-0">
					<p class="text-sm font-medium text-card-foreground">
						{resolveTitle(item.title, item.name_eng, item.name_jap, nameLanguage)}
					</p>
					<p class="text-xs text-muted-foreground">
						mal_id={item.mal_id} · {item.detected_by}
					</p>
				</div>
			{/snippet}
		</DismissedDecisionsSection>
	</Card.Content>
</Card.Root>

<TypeToConfirmDialog
	open={removeTarget !== null}
	onOpenChange={(open) => {
		if (!open) {
			removeUuid = null;
			// Already read in the dialog, so the card needn't repeat it.
			if (removeError) queue.error = '';
		}
	}}
	title="Delete from catalog"
	action={removeBlacklist ? 'Delete + block' : 'Delete'}
	busyAction="Deleting…"
	busy={removing}
	error={removeError}
	onConfirm={handleRemove}
>
	{#snippet description()}
		{#if removeTarget}
			This permanently deletes
			<strong>{resolveTitle(removeTarget.title, removeTarget.name_eng, removeTarget.name_jap, nameLanguage)}</strong>
			{#if removeTarget.anime_media_count <= 1}
				and its anime row{/if}. There is no undo short of restoring a backup.
		{/if}
	{/snippet}

	{#if removeTarget}
		{@const userData = userDataLine(removeTarget)}
		{#if userData}
			<p class="text-sm font-medium text-destructive flex items-start gap-1.5">
				<TriangleExclamationPoint class="size-4 shrink-0 mt-0.5" />
				<span>This also deletes {userData}, including watch history.</span>
			</p>
		{/if}
	{/if}

	<div class="flex items-start gap-2">
		<Checkbox id="delete-blacklist" bind:checked={removeBlacklist} disabled={removing} />
		<div class="min-w-0">
			<Label for="delete-blacklist" class="text-sm">Block it from being re-added</Label>
			<p class="text-xs text-muted-foreground">
				Records the MAL id so no sweep, probe or scrape brings it back. Off by default —
				there is no undo for a block, whereas a re-added entry just comes back here.
				Tick it for something that should never return.
			</p>
		</div>
	</div>
</TypeToConfirmDialog>
