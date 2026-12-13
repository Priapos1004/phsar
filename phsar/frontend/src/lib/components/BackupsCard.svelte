<script lang="ts">
    import { onMount, untrack } from 'svelte';
    import { api, ApiError } from '#lib/api.ts';
    import { Button } from '#lib/components/ui/button/index.ts';
    import * as Card from '#lib/components/ui/card/index.ts';
    import Tooltip from '#lib/components/Tooltip.svelte';
    import Notice from '#lib/components/Notice.svelte';
    import TypeToConfirmDialog from '#lib/components/TypeToConfirmDialog.svelte';
    import * as Select from '#lib/components/ui/select/index.ts';
    import { Input } from '#lib/components/ui/input/index.ts';
    import { Badge } from '#lib/components/ui/badge/index.ts';
    import { compareByRestorability } from '#lib/utils/backupStatus.ts';
    import ArrowUpDown from '@lucide/svelte/icons/arrow-up-down';
    import Check from '@lucide/svelte/icons/check';
    import Download from '@lucide/svelte/icons/download';
    import GitBranch from '@lucide/svelte/icons/git-branch';
    import LoaderCircle from '@lucide/svelte/icons/loader-circle';
    import Pencil from '@lucide/svelte/icons/pencil';
    import Pin from '@lucide/svelte/icons/pin';
    import PinOff from '@lucide/svelte/icons/pin-off';
    import Plus from '@lucide/svelte/icons/plus';
    import RotateCcw from '@lucide/svelte/icons/rotate-ccw';
    import Trash from '@lucide/svelte/icons/trash';
    import Upload from '@lucide/svelte/icons/upload';
    import X from '@lucide/svelte/icons/x';
    import { pushToast } from '#lib/stores/toast.ts';
    import { formatBytes, formatShortDateTime } from '#lib/utils/formatString.ts';
    import { addOptimisticJob, backupSaved, bumpJobsRefresh, onBump } from '#lib/stores/jobs.ts';
    import * as cls from '#lib/styles/classes.ts';
    import type { AdminJobResponse, AdminJobsPage, BackupListResponse, BackupMetadata, BackupSource } from '#lib/types/api.ts';

    // The admin page keeps every tab mounted; `visible` stops the poll below while
    // this one isn't shown (routes/admin/+page.svelte says why).
    let { visible = true }: { visible?: boolean } = $props();

    type SortOption = 'newest' | 'oldest' | 'largest' | 'status';

    const SORT_OPTIONS: { value: SortOption; label: string }[] = [
        { value: 'newest', label: 'Newest first' },
        { value: 'oldest', label: 'Oldest first' },
        { value: 'largest', label: 'Largest first' },
        { value: 'status', label: 'By restorability' },
    ];


    const SOURCE_LABELS: Record<BackupSource, string> = {
        manual: 'Manual',
        cron: 'Scheduled',
        pre_restore: 'Pre-restore',
        upload: 'Upload',
    };

    let backups = $state<BackupMetadata[]>([]);
    let loading = $state(true);
    let error = $state('');
    let sortBy = $state<SortOption>('newest');

    let creating = $state(false);
    // Any backup job still queued or running, whatever enqueued it, system jobs the
    // bell never shows included.
    let activeBackup = $state<AdminJobResponse | null>(null);
    let backupActive = $derived(activeBackup !== null);
    let spinnerLabel = $derived(
        activeBackup?.status === 'queued'
            ? 'Backup waiting in queue'
            : `Backup in progress${activeBackup?.stage ? `: ${activeBackup.stage}` : ''}`,
    );
    let uploading = $state(false);
    let confirmDeleteFilename = $state<string | null>(null);
    let deleting = $state(false);

    let editingFilename = $state<string | null>(null);
    let editNameInput = $state('');
    let savingName = $state(false);

    let restoreFilename = $state<string | null>(null);
    // The row being restored, so the confirm dialog can state its verdict.
    let restoreTarget = $derived(backups.find((b) => b.filename === restoreFilename));
    let restoring = $state(false);
    let restoreError = $state('');
    let restoreResultMessage = $state('');

    let fileInput: HTMLInputElement | null = $state(null);

    let sortedBackups = $derived.by(() => {
        const sorted = [...backups];
        switch (sortBy) {
            case 'newest':
                sorted.sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime());
                // Pin Current to the top of newest-first so post-restore state
                // stays salient even when the restored dump is older. Other
                // sorts are explicit user choices and respect their order.
                {
                    const currentIdx = sorted.findIndex((b) => b.is_current);
                    if (currentIdx > 0) {
                        const [current] = sorted.splice(currentIdx, 1);
                        sorted.unshift(current);
                    }
                }
                break;
            case 'oldest':
                sorted.sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime());
                break;
            case 'largest':
                sorted.sort((a, b) => b.size_bytes - a.size_bytes);
                break;
            case 'status':
                sorted.sort(compareByRestorability);
                break;
        }
        return sorted;
    });

    // The live schema revision, straight from the server. Deliberately NOT derived
    // from "whichever dump is schema_current": that made it unavailable right after
    // a migration, when no dump matches — exactly when the amber badges need to name
    // what they're outdated against.
    let dbRevision = $state<string | null>(null);

    export async function refresh() {
        // Don't flip `loading` here: it gates the whole list behind a one-line
        // "Loading…" placeholder, so a refetch collapses the list, the page
        // height drops, and the browser scroll snaps to the top. `loading`
        // starts true for the initial mount and stays false afterward — the
        // keyed {#each} diffs the new rows in place (silent refresh, matching
        // MergeCandidatesCard), so unpin/rename/delete don't jump the page.
        error = '';
        try {
            const resp = await api.get<BackupListResponse>('/admin/backups');
            backups = resp.backups;
            dbRevision = resp.db_revision;
        } catch (err) {
            error = err instanceof ApiError ? err.detail : 'Failed to load backups';
        } finally {
            loading = false;
        }
    }

    // The check runs on mount even on a hidden tab: it sets the baseline that
    // a backup succeeding before the tab is first shown is measured against.
    onMount(() => {
        void refresh();
        void checkActive();
    });

    let lastCheckAt = 0;
    let checkSeq = 0;
    // The last check that settled while it was still the newest.
    let settledSeq = 0;
    // The succeeded backups among the newest, as of the last check; undefined before
    // the first one, which the mount's own list fetch covers.
    let savedKey: string | undefined;

    function progressKey(job: AdminJobResponse | null): string | null {
        return job && `${job.uuid} ${job.status} ${job.stage}`;
    }

    async function checkActive() {
        lastCheckAt = Date.now();
        const seq = ++checkSeq;
        try {
            // Newest first, and the worker takes jobs in order, so an active backup
            // is always among the newest few.
            const resp = await api.get<AdminJobsPage>('/admin/jobs?kind=backup&limit=5');
            // Checks can overlap; an older one's answer would undo a newer one's.
            if (seq !== checkSeq) return;
            const next = resp.items.find((j) => j.status === 'queued' || j.status === 'running') ?? null;
            // A new succeeded backup means a new dump. Watching that rather than the
            // spinner stopping also catches a backup that started and ended between
            // two idle checks, which is most nightly ones.
            const saved = resp.items.filter((j) => j.status === 'succeeded').map((j) => j.uuid).join();
            if (savedKey !== undefined && saved !== savedKey) void refresh();
            savedKey = saved;
            // The bell polls on its own clock; nudge it whenever the backup moves, so
            // the two never disagree for the length of a poll.
            if (progressKey(next) !== progressKey(activeBackup)) bumpJobsRefresh();
            activeBackup = next;
        } catch {
            // A missed check leaves the spinner as it was; the next one corrects it.
        } finally {
            if (seq === checkSeq) settledSeq = seq;
        }
    }

    // Skips a tick while the newest check is out; AdminJobsLogTab's poll says why.
    function poll() {
        if (settledSeq === checkSeq) void checkActive();
    }

    // Fast while a backup runs, so the stage stays current; slow otherwise, so a
    // backup the bell never shows still turns up within half a minute. Gated on
    // `visible` and caught up on elapsed time like AdminJobsLogTab's polling effect,
    // whose comment says why.
    $effect(() => {
        if (!visible) return;
        const delay = backupActive ? 1000 : 30000;
        if (Date.now() - lastCheckAt >= delay) untrack(poll);
        const id = setInterval(poll, delay);
        return () => clearInterval(id);
    });

    // The bell bumps `backupSaved` when it observes a newly-succeeded backup job:
    // check at once, so the spinner drops and the new row appears in the same moment
    // the bell marks it done rather than at this card's next poll.
    $effect(() => onBump(backupSaved, () => void checkActive()));

    async function handleCreate() {
        if (creating) return;
        creating = true;
        error = '';
        try {
            const { job_uuid } = await api.post<{ job_uuid: string }>('/admin/backups', {});
            // Seed the bell with a queued stub keyed on the real job_uuid so the
            // next /jobs/mine fetch reconciles it into the real row.
            addOptimisticJob({
                uuid: job_uuid,
                kind: 'backup',
                // Optimistic stub — reconciled against the server row on
                // the next /jobs/mine fetch, so any version is fine here.
                version: 1,
                status: 'queued',
                payload: { source: 'manual' },
                stage: null,
                items_total: null,
                items_done: 0,
                result_summary: null,
                error_message: null,
                created_at: new Date().toISOString(),
                started_at: null,
                finished_at: null,
            });
            pushToast("Backup queued. We'll let you know when it's ready.");
            await checkActive();
        } catch (err) {
            error = err instanceof ApiError ? err.detail : 'Failed to queue backup';
        } finally {
            creating = false;
        }
    }

    async function handleUpload(event: Event) {
        const target = event.target as HTMLInputElement;
        const file = target.files?.[0];
        if (!file) return;

        uploading = true;
        error = '';
        try {
            const formData = new FormData();
            formData.append('file', file);
            await api.postMultipart<BackupMetadata>('/admin/backups/upload', formData);
            await refresh();
        } catch (err) {
            error = err instanceof ApiError ? err.detail : 'Failed to upload backup';
        } finally {
            uploading = false;
            if (fileInput) fileInput.value = '';
        }
    }

    async function handleDelete(filename: string) {
        deleting = true;
        error = '';
        try {
            await api.del(`/admin/backups/${encodeURIComponent(filename)}`);
            confirmDeleteFilename = null;
            await refresh();
        } catch (err) {
            error = err instanceof ApiError ? err.detail : 'Failed to delete backup';
        } finally {
            deleting = false;
        }
    }

    function openRename(b: BackupMetadata) {
        editingFilename = b.filename;
        editNameInput = b.name ?? '';
    }

    async function saveName(filename: string, name: string | null) {
        if (savingName) return;
        savingName = true;
        error = '';
        try {
            await api.patch<BackupMetadata>(`/admin/backups/${encodeURIComponent(filename)}`, { name });
            editingFilename = null;
            await refresh();
        } catch (err) {
            error = err instanceof ApiError ? err.detail : 'Failed to rename backup';
        } finally {
            savingName = false;
        }
    }

    // Empty input clears the name (unpins from auto-retention).
    const handleRename = (filename: string) => saveName(filename, editNameInput.trim() || null);
    // One-click unpin from the row action (pinned rows only) — unpinning never
    // requires entering edit mode. Saving a blank name in the editor also clears it.
    const handleUnpin = (filename: string) => saveName(filename, null);

    async function handleDownload(filename: string) {
        error = '';
        try {
            await api.downloadBlob(`/admin/backups/${encodeURIComponent(filename)}`, filename);
        } catch (err) {
            error = err instanceof ApiError ? err.detail : 'Failed to download backup';
        }
    }

    function openRestore(filename: string) {
        restoreFilename = filename;
        restoreError = '';
        restoreResultMessage = '';
    }

    async function handleRestore(confirm: string) {
        if (!restoreFilename) return;
        restoring = true;
        restoreError = '';
        try {
            const snapshot = await api.post<BackupMetadata>(
                `/admin/backups/${encodeURIComponent(restoreFilename)}/restore`,
                { confirm },
            );
            restoreResultMessage = `Restore complete. Pre-restore snapshot saved as ${snapshot.filename}.`;
            restoreFilename = null;
            await refresh();
        } catch (err) {
            restoreError = err instanceof ApiError ? err.detail : 'Failed to restore backup';
        } finally {
            restoring = false;
        }
    }
</script>

<Card.Root>
    <Card.Header>
        <div class="flex items-center justify-between flex-wrap gap-2">
            <h2 class="flex items-center gap-2 text-lg font-semibold text-card-foreground">
                Backups ({backups.length})
                {#if backupActive}
                    <Tooltip text={spinnerLabel}>
                        <LoaderCircle class="size-4 animate-spin text-primary" aria-label="Backup in progress" />
                    </Tooltip>
                {/if}
            </h2>
            <div class="flex items-center gap-2">
                <Button size="sm" onclick={handleCreate} disabled={creating || backupActive}>
                    <Plus class="size-4 mr-1" />
                    Create backup
                </Button>
                <Button size="sm" variant="secondary" onclick={() => fileInput?.click()} disabled={uploading}>
                    <Upload class="size-4 mr-1" />
                    {uploading ? 'Uploading...' : 'Upload'}
                </Button>
                <input
                    type="file"
                    accept=".dump"
                    class="hidden"
                    bind:this={fileInput}
                    onchange={handleUpload}
                />
            </div>
        </div>
    </Card.Header>
    <Card.Content class="space-y-4">
        {#if error}
            <p class="text-destructive text-sm">{error}</p>
        {/if}
        {#if restoreResultMessage}
            <p class="text-primary text-sm">{restoreResultMessage}</p>
        {/if}

        <div class="flex items-center gap-2">
            <ArrowUpDown class="size-4 text-muted-foreground" />
            <Select.Root type="single" value={sortBy} onValueChange={(v) => { if (v) sortBy = v as SortOption; }}>
                <Select.Trigger class="w-44 h-8 text-sm">
                    {SORT_OPTIONS.find(o => o.value === sortBy)?.label}
                </Select.Trigger>
                <Select.Content>
                    {#each SORT_OPTIONS as opt}
                        <Select.Item value={opt.value}>{opt.label}</Select.Item>
                    {/each}
                </Select.Content>
            </Select.Root>
            <!-- The live schema revision, as the reference every row's own revision is
                 compared against. `ml-auto` on the Tooltip, whose span is the row's flex
                 item, so it sits at the far right of the controls row. It comes from the
                 response envelope (see the `load` comment) — null ONLY when the server could
                 not read it, which no backup can fix. -->
            <Tooltip
                class="ml-auto text-xs text-muted-foreground {cls.tooltipHint}"
                text={dbRevision
                    ? `The database is at Alembic revision ${dbRevision}. A dump on a different revision would roll the schema back if restored.`
                    : 'The live schema revision couldn’t be read from the database, so no dump can be confirmed against it.'}
            >
                <span data-testid="live-db-revision">
                    DB schema <code class="text-card-foreground">{dbRevision?.slice(0, 8) ?? 'unknown'}</code>
                </span>
            </Tooltip>
        </div>

        {#if loading}
            <p class="text-muted-foreground text-sm">Loading backups...</p>
        {:else if sortedBackups.length === 0}
            <p class="text-muted-foreground text-sm">No backups yet.</p>
        {:else}
            <div class="space-y-3">
                {#each sortedBackups as b (b.filename)}
                    <!-- From sm the actions end the filename line, so the details below get the
                         row's full width; below sm they take the last line, as beside a filename
                         they'd leave it ~170px. The grid places them, so there is one copy. -->
                    <div class="grid sm:grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-1 rounded-lg border px-4 py-3 {b.is_current ? 'border-blue-500/50 bg-blue-500/5' : 'bg-muted/30'}">
                        <div class="min-w-0 space-y-1">
                            {#if editingFilename === b.filename}
                                <div class="flex items-center gap-1.5">
                                    <Input
                                        class="h-8 text-sm"
                                        bind:value={editNameInput}
                                        placeholder="Name this backup to keep it"
                                        disabled={savingName}
                                        onkeydown={(e: KeyboardEvent) => {
                                            if (e.key === 'Enter' && !savingName) handleRename(b.filename);
                                            if (e.key === 'Escape') editingFilename = null;
                                        }}
                                    />
                                    <Tooltip text="Save name">
                                        {#snippet trigger(props)}
                                            <Button {...props} variant="secondary" size="sm" onclick={() => handleRename(b.filename)} disabled={savingName} aria-label="Save name">
                                                <Check class="size-4" />
                                            </Button>
                                        {/snippet}
                                    </Tooltip>
                                    <Tooltip text="Cancel">
                                        {#snippet trigger(props)}
                                            <Button {...props} variant="ghost" size="sm" onclick={() => (editingFilename = null)} disabled={savingName} aria-label="Cancel">
                                                <X class="size-4" />
                                            </Button>
                                        {/snippet}
                                    </Tooltip>
                                </div>
                            {:else if b.name}
                                <div class="flex items-center gap-2 flex-wrap">
                                    <span class="text-sm font-semibold text-card-foreground">{b.name}</span>
                                    <Badge class="bg-amber-500/15 text-amber-500">
                                        <Pin class="size-3 mr-1" />
                                        Pinned
                                    </Badge>
                                </div>
                            {/if}
                            <div class="flex items-center gap-2 flex-wrap">
                                <code class="text-sm text-card-foreground">{b.filename}</code>
                                {#if b.is_current}
                                    <Badge class="bg-blue-500/15 text-blue-400">
                                        <GitBranch class="size-3 mr-1" />
                                        Current
                                    </Badge>
                                {/if}
                                <!-- One pill per dump, straight off the server's `status` — the
                                     same field the "By restorability" sort and the startup
                                     self-heal read. A schema mismatch REPLACES "ok" rather than
                                     sitting beside it: both at once reads as contradictory. -->
                                {#if b.status === 'corrupt'}
                                    <Badge class="bg-destructive/15 text-destructive">corrupt</Badge>
                                {:else if b.status === 'outdated'}
                                    <Tooltip
                                        text="Dumped at {b.alembic_revision}; the database is now at {dbRevision ?? 'a newer revision'}. Restoring this would roll the schema back under the running app."
                                    >
                                        <Badge class="bg-amber-500/15 text-amber-500">schema outdated</Badge>
                                    </Tooltip>
                                {:else if b.status === 'ok'}
                                    <Badge>ok</Badge>
                                {:else}
                                    <Tooltip text="This dump records no schema revision, so we can't confirm it would restore cleanly. The next backup will record one.">
                                        <Badge class="bg-muted text-muted-foreground">unknown</Badge>
                                    </Tooltip>
                                {/if}
                                <Badge class="bg-primary/10 text-primary">{SOURCE_LABELS[b.source]}</Badge>
                            </div>
                        </div>
                        <div class="min-w-0 space-y-1 sm:col-span-2">
                            <div class="text-xs text-muted-foreground flex gap-x-3 gap-y-0.5 flex-wrap">
                                <span>Created {formatShortDateTime(b.created_at)}</span>
                                <span>{formatBytes(b.size_bytes)}</span>
                                <!-- Sits with the other catalog facts rather than among the
                                     badges: it's a reference value, not a status. The badge
                                     row already carries the verdict it feeds. -->
                                {#if b.alembic_revision}
                                    <span>schema <code>{b.alembic_revision.slice(0, 8)}</code></span>
                                {/if}
                            </div>
                            {#if b.is_current && b.previous_state}
                                <p class="text-xs text-muted-foreground">
                                    Previous state saved as <code>{b.previous_state}</code>
                                </p>
                            {/if}
                            {#if b.source === 'pre_restore' && b.restored_to}
                                <p class="text-xs text-muted-foreground">
                                    Snapshot of the state before restoring <code>{b.restored_to}</code>
                                </p>
                            {/if}
                        </div>
                        <div class="flex gap-1 justify-self-end sm:col-start-2 sm:row-start-1 sm:self-start sm:-mt-1.5">
                            <Tooltip text={b.name ? 'Rename' : 'Name backup to keep it'}>
                                {#snippet trigger(props)}
                                    <Button
                                        {...props}
                                        variant="ghost"
                                        size="sm"
                                        onclick={() => openRename(b)}
                                        aria-label={b.name ? 'Rename backup' : 'Name backup to keep it'}
                                    >
                                        <Pencil class="size-4" />
                                    </Button>
                                {/snippet}
                            </Tooltip>
                            {#if b.name}
                                <Tooltip text="Remove name (unpin)">
                                    {#snippet trigger(props)}
                                        <Button
                                            {...props}
                                            variant="ghost"
                                            size="sm"
                                            onclick={() => handleUnpin(b.filename)}
                                            disabled={savingName}
                                            aria-label="Remove name (unpin)"
                                        >
                                            <PinOff class="size-4 text-destructive" />
                                        </Button>
                                    {/snippet}
                                </Tooltip>
                            {/if}
                            <Tooltip text="Download">
                                {#snippet trigger(props)}
                                    <Button {...props} variant="ghost" size="sm" onclick={() => handleDownload(b.filename)} aria-label="Download">
                                        <Download class="size-4" />
                                    </Button>
                                {/snippet}
                            </Tooltip>
                            <Tooltip text="Restore from this backup">
                                {#snippet trigger(props)}
                                    <Button
                                        {...props}
                                        variant="ghost"
                                        size="sm"
                                        onclick={() => openRestore(b.filename)}
                                        disabled={b.integrity === 'corrupt'}
                                        aria-label="Restore from this backup"
                                    >
                                        <RotateCcw class="size-4 text-destructive" />
                                    </Button>
                                {/snippet}
                            </Tooltip>
                            {#if confirmDeleteFilename === b.filename}
                                <div class="flex gap-1.5">
                                    <Button variant="secondary" size="sm" onclick={() => (confirmDeleteFilename = null)} disabled={deleting}>
                                        Cancel
                                    </Button>
                                    <Button variant="destructive" size="sm" onclick={() => handleDelete(b.filename)} disabled={deleting}>
                                        {deleting ? '...' : 'Confirm'}
                                    </Button>
                                </div>
                            {:else}
                                <Tooltip text="Delete backup">
                                    {#snippet trigger(props)}
                                        <Button {...props} variant="ghost" size="sm" onclick={() => (confirmDeleteFilename = b.filename)} aria-label="Delete backup">
                                            <Trash class="size-4 text-destructive" />
                                        </Button>
                                    {/snippet}
                                </Tooltip>
                            {/if}
                        </div>
                    </div>
                {/each}
            </div>
        {/if}
    </Card.Content>
</Card.Root>

<TypeToConfirmDialog
    open={restoreFilename !== null}
    onOpenChange={(open) => { if (!open) restoreFilename = null; }}
    title="Restore from backup"
    action="Restore now"
    busyAction="Restoring…"
    busy={restoring}
    error={restoreError}
    onConfirm={handleRestore}
>
    {#snippet description()}
        This will replace the current database with the contents of
        <code>{restoreFilename}</code>. A pre-restore snapshot will be
        taken automatically.
    {/snippet}
    <!-- The restorability verdict AT THE POINT OF DECISION: the modal covers the
         row badge that carries it in the list. Restoring a non-`ok` dump stays
         allowed — it just may not be silent. No `corrupt` arm: the restore
         trigger is disabled for those, so this dialog can't open on one. -->
    {#if restoreTarget && restoreTarget.status !== 'ok'}
        <Notice>
            {#if restoreTarget.status === 'outdated'}
                This dump is on Alembic revision <code>{restoreTarget.alembic_revision}</code>
                but the database is at <code>{dbRevision ?? 'a newer revision'}</code>.
                Restoring it rolls the schema back under the running app — expect
                errors until you redeploy a matching version.
            {:else}
                This dump records no schema revision, so there is no way to confirm
                it matches the running app before restoring it.
            {/if}
        </Notice>
    {/if}
</TypeToConfirmDialog>
