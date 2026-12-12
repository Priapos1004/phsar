<script lang="ts">
	import { getContext, onDestroy } from 'svelte';
	import Bell from '@lucide/svelte/icons/bell';
	import ChevronRight from '@lucide/svelte/icons/chevron-right';
	import Database from '@lucide/svelte/icons/database';
	import RefreshCw from '@lucide/svelte/icons/refresh-cw';
	import Settings from '@lucide/svelte/icons/settings';
	import CircleCheck from '@lucide/svelte/icons/circle-check';
	import CircleX from '@lucide/svelte/icons/circle-x';
	import LoaderCircle from '@lucide/svelte/icons/loader-circle';
	import * as DropdownMenu from '#lib/components/ui/dropdown-menu/index.ts';
	import { api, ApiError } from '#lib/api.ts';
	import {
		bumpBackupSaved,
		bumpCatalogueChanged,
		curationRefresh,
		jobsRefresh,
		onBump,
		optimisticJobs,
		reconcileOptimisticJobs,
	} from '#lib/stores/jobs.ts';
	import { BELL_CURATION_SEEN_KEY, BELL_LOGIN_KEY, BELL_SEEN_KEY } from '#lib/stores/bell-session.ts';
	import { pushToast, type ToastVariant } from '#lib/stores/toast.ts';
	import { formatBytes, formatJobKind, JOB_SUCCESS_HREF, percentOf } from '#lib/utils/formatString.ts';
	import type { BackupResultSummary, CurationPendingCounts, Job, JobStatus } from '#lib/types/api.ts';
	import * as cls from '#lib/styles/classes.ts';

	const getUserRole = getContext<() => string | null>('userRole');
	let isAdmin = $derived(getUserRole?.() === 'admin');

	// 2s while anything is queued/running — short backups can transition
	// Dumping → Applying retention → Done in 3–5s total, so the previous 4s
	// cadence often skipped stages entirely. /jobs/mine is one cheap SELECT
	// and active polling is bounded by job duration (idle stays at 30s), so
	// the extra request rate is well inside the self-hosted load budget.
	const ACTIVE_POLL_MS = 2000;
	const IDLE_POLL_MS = 30000;
	// Cap the dropdown so a noisy session (max 4 active per JOBS_PER_USER_LIMIT
	// + recent finishes) stays readable. Older entries live on /library/add.
	const MAX_VISIBLE = 5;

	// Captured once per tab/session. The bell only surfaces jobs created
	// after this point — completed jobs from prior sessions live on the
	// /library/add "recent additions" panel, not here.
	function readOrInitSessionTimestamp(key: string): string {
		if (typeof sessionStorage === 'undefined') return new Date().toISOString();
		const existing = sessionStorage.getItem(key);
		if (existing) return existing;
		const now = new Date().toISOString();
		sessionStorage.setItem(key, now);
		return now;
	}

	function loadSeen(): Set<string> {
		if (typeof sessionStorage === 'undefined') return new Set();
		const raw = sessionStorage.getItem(BELL_SEEN_KEY);
		if (!raw) return new Set();
		try {
			const parsed = JSON.parse(raw);
			return Array.isArray(parsed) ? new Set(parsed) : new Set();
		} catch {
			return new Set();
		}
	}

	function loadCurationSeen(): number {
		if (typeof sessionStorage === 'undefined') return 0;
		const raw = sessionStorage.getItem(BELL_CURATION_SEEN_KEY);
		if (!raw) return 0;
		const n = Number(raw);
		return Number.isFinite(n) && n >= 0 ? n : 0;
	}

	const sessionStart = readOrInitSessionTimestamp(BELL_LOGIN_KEY);

	let jobs = $state<Job[]>([]);
	// Pinned admin reminder: pending merge + split + delete candidates. Polled
	// alongside /jobs/mine when isAdmin, otherwise stays at 0. The badge
	// counts (pending - already-acknowledged) so a fresh login surfaces
	// the work, opening the bell clears it, and later-arriving candidates
	// re-bump.
	let curationCounts = $state<CurationPendingCounts>({ merge: 0, split: 0, delete: 0 });
	let curationSeenCount = $state(loadCurationSeen());
	let totalPending = $derived(
		curationCounts.merge + curationCounts.split + curationCounts.delete,
	);
	// Built here rather than as inline {#if} chains in the markup: each kind
	// would otherwise need its own value block plus a separator condition to
	// place the commas. Here a new kind is one array entry.
	let curationParts = $derived(
		[
			{ n: curationCounts.merge, word: 'merge' },
			{ n: curationCounts.split, word: 'split' },
			{ n: curationCounts.delete, word: 'deletion' },
		]
			.filter((p) => p.n > 0)
			.map((p) => `${p.n} ${p.word}${p.n === 1 ? '' : 's'}`),
	);
	let unseenCuration = $derived(Math.max(0, totalPending - curationSeenCount));
	// UUID-based "seen" tracking: storing finished_at would couple "seen"
	// detection to client-server clock alignment. UUIDs are stable.
	let seenUuids = $state(loadSeen());
	let dropdownOpen = $state(false);
	let contentRef = $state<HTMLElement | null>(null);
	let pollTimer: ReturnType<typeof setTimeout> | null = null;
	let stopped = false;
	// Succeeded jobs already announced, so one still in /jobs/mine's window doesn't
	// re-bump on every poll.
	let announcedSavedUuids = new Set<string>();
	// Per-fetch status snapshot + a once-only toast guard, both non-reactive.
	// A completion toast fires only on an active→finished TRANSITION (prev
	// status was queued/running). Starting empty means jobs already finished
	// on the first fetch never toast, and toastedUuids stops a double-fire if
	// a scheduled poll and a jobsRefresh fetch overlap on the same transition.
	let prevStatusByUuid = new Map<string, JobStatus>();
	let toastedUuids = new Set<string>();
	// Block re-clicks while a retry is in flight so each click maps to one job.
	let retryingUuid = $state<string | null>(null);

	// Optimistic rows live in front of fetched rows so the queued state is
	// visible immediately. Once a fetch lands the real row with the same UUID,
	// reconcileOptimisticJobs prunes the optimistic copy and the merge collapses
	// to a single entry.
	let mergedJobs = $derived.by(() => {
		const fetchedUuids = new Set(jobs.map((j) => j.uuid));
		const stillOptimistic = $optimisticJobs.filter((j) => !fetchedUuids.has(j.uuid));
		return [...stillOptimistic, ...jobs];
	});
	let visibleJobs = $derived(mergedJobs.filter((j) => j.created_at >= sessionStart));
	// Cap the dropdown rendering. Badge math still uses the full visibleJobs
	// list so a user with 6 active scrapes sees an honest count even though
	// only 5 rows render. Older entries are reachable on /library/add.
	let displayedJobs = $derived(visibleJobs.slice(0, MAX_VISIBLE));
	let activeJobs = $derived(
		visibleJobs.filter((j) => j.status === 'queued' || j.status === 'running'),
	);
	// Active jobs are dismissible like finished ones now: opening the bell marks
	// them seen, so the badge can clear even while a job is still fetching. The
	// completion toast is what announces the result afterwards. pollDelay still
	// keys off the full activeJobs list so cadence stays fast post-dismiss.
	let unseenActive = $derived(activeJobs.filter((j) => !seenUuids.has(j.uuid)));
	let unseenFinished = $derived(
		visibleJobs.filter(
			(j) =>
				(j.status === 'succeeded' || j.status === 'failed') && !seenUuids.has(j.uuid),
		),
	);
	let badgeCount = $derived(unseenActive.length + unseenFinished.length + unseenCuration);
	let hiddenCount = $derived(Math.max(0, visibleJobs.length - MAX_VISIBLE));
	let pollDelay = $derived(activeJobs.length > 0 ? ACTIVE_POLL_MS : IDLE_POLL_MS);

	async function fetchCurationCounts() {
		if (!isAdmin) return;
		try {
			curationCounts = await api.get<CurationPendingCounts>('/admin/curation/pending-counts');
		} catch (err) {
			// Quiet failure — the bell still works without the pinned row.
			// 401 will be handled by the regular fetchJobs path which also runs each tick.
			if (!(err instanceof ApiError && err.status === 401)) {
				console.error('Curation counts poll failed:', err);
			}
		}
	}

	async function fetchJobs() {
		try {
			const fresh = await api.get<Job[]>('/jobs/mine');
			jobs = fresh;
			// Drop any optimistic rows that have now landed in /jobs/mine so the
			// dropdown shows a single canonical entry per UUID.
			reconcileOptimisticJobs(fresh);
			// Announce newly-succeeded jobs so their listeners refresh without a
			// manual reload. One UUID set covers both kinds because job UUIDs are
			// globally unique.
			let anyScrape = false;
			let anyBackup = false;
			for (const job of fresh) {
				if (job.status !== 'succeeded') continue;
				if (job.created_at < sessionStart) continue;
				if (announcedSavedUuids.has(job.uuid)) continue;
				if (job.kind === 'user_scrape') {
					announcedSavedUuids.add(job.uuid);
					anyScrape = true;
				} else if (job.kind === 'backup') {
					announcedSavedUuids.add(job.uuid);
					anyBackup = true;
				}
			}
			if (anyScrape) bumpCatalogueChanged();
			if (anyBackup) bumpBackupSaved();

			// Completion toasts: fire once when a job we watched go active
			// flips to finished. Restore/sweep are intentionally excluded
			// (toastForJob returns null) — a restore hard-navigates the admin
			// off-page, and sweeps are system jobs.
			for (const job of fresh) {
				if (job.created_at < sessionStart) continue;
				if (toastedUuids.has(job.uuid)) continue;
				const prev = prevStatusByUuid.get(job.uuid);
				const wasActive = prev === 'queued' || prev === 'running';
				const nowFinished = job.status === 'succeeded' || job.status === 'failed';
				if (!wasActive || !nowFinished) continue;
				const toast = toastForJob(job);
				if (!toast) continue;
				toastedUuids.add(job.uuid);
				pushToast(toast.message, toast.variant);
			}
			// Rebuild the snapshot from this fetch so the next one can detect
			// the next transition.
			prevStatusByUuid = new Map(fresh.map((j) => [j.uuid, j.status]));
		} catch (err) {
			// 401 means logged out — the global ApiError handler in api.ts will
			// redirect on maintenance; for plain auth failures we just stop
			// polling silently.
			if (err instanceof ApiError && err.status === 401) {
				stopPolling();
				return;
			}
			console.error('JobBell poll failed:', err);
		}
	}

	async function tick() {
		pollTimer = null;
		await fetchJobs();
		await fetchCurationCounts();
		schedule();
	}

	function schedule() {
		if (stopped) return;
		clearTimer();
		pollTimer = setTimeout(tick, pollDelay);
	}

	function clearTimer() {
		if (pollTimer !== null) {
			clearTimeout(pollTimer);
			pollTimer = null;
		}
	}

	function stopPolling() {
		stopped = true;
		clearTimer();
	}

	$effect(() => {
		// Kick off the first fetch immediately on mount; subsequent ticks
		// follow the active/idle cadence.
		void tick();
		return stopPolling;
	});

	// The timer reads the active/idle delay only when set, so re-arm a waiting
	// timer whenever the delay changes: a job that turns up active between
	// ticks would otherwise still wait out the idle delay. A tick in flight
	// re-arms when done, so arming here as well would let two ticks overlap.
	$effect(() => {
		void pollDelay;
		if (pollTimer !== null) schedule();
	});
	$effect(() => onBump(jobsRefresh, () => void fetchJobs()));
	// Merge/split candidate actions bump curationRefresh so the pinned
	// reminder drops the resolved item without waiting for the next poll.
	$effect(() => onBump(curationRefresh, () => void fetchCurationCounts()));

	$effect(() => {
		// Mark every currently-visible job (active OR finished) as seen the
		// moment the dropdown opens. Acknowledging running jobs too is what
		// lets the badge clear while a job is still fetching — the completion
		// toast announces the result later, so a seen-while-running job stays
		// out of the badge when it finishes.
		if (!dropdownOpen) return;
		const updated = new Set(seenUuids);
		let changed = false;
		for (const job of visibleJobs) {
			if (!updated.has(job.uuid)) {
				updated.add(job.uuid);
				changed = true;
			}
		}
		if (!changed) return;
		seenUuids = updated;
		if (typeof sessionStorage !== 'undefined') {
			sessionStorage.setItem(BELL_SEEN_KEY, JSON.stringify([...updated]));
		}
	});

	$effect(() => {
		// Same pattern as the finished-jobs ack above, but for curation.
		// Snapshotting the current total clears the unseen contribution
		// and "raises the floor" so a later-arriving candidate re-bumps.
		if (!dropdownOpen) return;
		if (totalPending <= curationSeenCount) return;
		curationSeenCount = totalPending;
		if (typeof sessionStorage !== 'undefined') {
			sessionStorage.setItem(BELL_CURATION_SEEN_KEY, String(totalPending));
		}
	});

	$effect(() => {
		// When admin resolves a candidate, totalPending drops; without
		// this clamp the seenCount stays stale-high and a later-arriving
		// candidate that brings total back up to the old number wouldn't
		// re-bump the badge.
		if (curationSeenCount <= totalPending) return;
		curationSeenCount = totalPending;
		if (typeof sessionStorage !== 'undefined') {
			sessionStorage.setItem(BELL_CURATION_SEEN_KEY, String(totalPending));
		}
	});

	function statusIcon(job: Job) {
		if (job.status === 'running') return LoaderCircle;
		if (job.status === 'succeeded') return CircleCheck;
		if (job.status === 'failed') return CircleX;
		// Queued is the most ambiguous state — convey kind here. Lifecycle
		// icons (spinner/check/X) are universal once work starts.
		if (job.kind === 'backup' || job.kind === 'restore') return Database;
		return Bell;
	}

	function statusColor(job: Job): string {
		if (job.status === 'succeeded') return 'text-green-500';
		if (job.status === 'failed') return 'text-destructive';
		if (job.status === 'running') return 'text-primary';
		return 'text-muted-foreground';
	}

	function progressPercent(job: Job): number | null {
		if (job.items_total === null || job.items_total === 0) return null;
		// Cap at 100 because backends can over-report items_done (a child
		// batch occasionally finishes more items than the initial total
		// estimate); the bell shouldn't render a 137% progress bar.
		return Math.min(100, Math.round(percentOf(job.items_done, job.items_total)));
	}

	function describeJob(job: Job): string {
		if (job.kind === 'backup') return 'Backup';
		if (job.kind === 'restore') {
			const filename = typeof job.payload?.filename === 'string' ? job.payload.filename : null;
			return filename ? `Restored from ${filename}` : 'Restore';
		}
		const query = typeof job.payload?.query === 'string' ? job.payload.query : null;
		if (query) return `Add: "${query}"`;
		return formatJobKind(job.kind);
	}

	// Where a finished row navigates when clicked, or null if it isn't a link.
	// Only *succeeded* rows link (failed rows keep their retry button instead);
	// the per-kind destination lives in JOB_SUCCESS_HREF.
	function rowHref(job: Job): string | null {
		if (job.status !== 'succeeded') return null;
		return JOB_SUCCESS_HREF[job.kind] ?? null;
	}

	// The completion-toast copy + color for a finished job, or null for kinds
	// that shouldn't toast (restore, sweeps).
	function toastForJob(job: Job): { message: string; variant: ToastVariant } | null {
		const succeeded = job.status === 'succeeded';
		if (job.kind === 'user_scrape') {
			const query = typeof job.payload?.query === 'string' ? job.payload.query : null;
			const label = query ? `"${query}"` : 'anime';
			return succeeded
				? { message: `Added ${label} to your library.`, variant: 'success' }
				: { message: `Couldn't add ${label}.`, variant: 'error' };
		}
		if (job.kind === 'backup') {
			return succeeded
				? { message: 'Backup completed.', variant: 'success' }
				: { message: 'Backup failed.', variant: 'error' };
		}
		return null;
	}

	function canRetry(job: Job): boolean {
		if (job.status !== 'failed' || !isRetryable(job)) return false;
		if (job.kind === 'user_scrape') return typeof job.payload?.query === 'string';
		if (job.kind === 'backup') return true;
		return false;
	}

	function isRetryable(job: Job): boolean {
		// Default true — only the dispatcher's PermanentPhsarError path stamps
		// retryable=false. Missing field (older rows, non-job errors) → still
		// retryable so we don't break the historical bell behavior.
		const flag = job.result_summary?.retryable;
		return flag !== false;
	}

	function describeError(job: Job): string {
		// Backend stamps result_summary.error_category for failure modes that
		// have a clear user-facing message. Anything not categorized falls
		// through to the raw error_message — custom domain errors
		// (AnimeNotFoundError, MainMediaNotFoundError, MalIdAlreadyExistsError)
		// already carry their own copy so the raw text is already friendly.
		const category = job.result_summary?.error_category;
		if (category === 'upstream_outage') {
			return 'Anime database is temporarily unavailable. Please retry in a few minutes.';
		}
		if (category === 'backup_disk_full') {
			return 'Backup volume is full. Free disk space and retry.';
		}
		if (category === 'backup_corrupt') {
			return 'Backup archive failed integrity check. Retrying may produce a clean dump.';
		}
		return job.error_message ?? 'Failed';
	}

	async function retryJob(job: Job, event: MouseEvent) {
		event.stopPropagation();
		if (retryingUuid !== null) return;
		retryingUuid = job.uuid;
		try {
			if (job.kind === 'backup') {
				const label = typeof job.payload?.label === 'string' ? job.payload.label : null;
				await api.post('/admin/backups', label ? { label } : {});
			} else {
				const query = typeof job.payload?.query === 'string' ? job.payload.query : null;
				if (!query) return;
				await api.post('/jobs/scrape', { query });
			}
			await fetchJobs();
		} catch (err) {
			console.error('Retry failed:', err);
		} finally {
			retryingUuid = null;
		}
	}

	onDestroy(stopPolling);
</script>

{#snippet jobRow(job: Job)}
	{@const Icon = statusIcon(job)}
	{@const pct = progressPercent(job)}
	{@const href = rowHref(job)}
	{@const description = describeJob(job)}
	<div class="flex items-start gap-2">
		<Icon
			class="w-4 h-4 mt-0.5 shrink-0 {statusColor(job)} {job.status === 'running'
				? 'animate-spin'
				: ''}"
		/>
		<div class="flex-1 min-w-0">
			<div class="text-sm font-medium truncate" title={description}>{description}</div>
			{#if job.status === 'running' && job.stage}
				<div class="text-xs text-muted-foreground">
					{job.stage}{pct !== null ? ` — ${job.items_done}/${job.items_total}` : ''}
				</div>
				{#if pct !== null}
					<div class="mt-1 h-1 bg-muted rounded overflow-hidden">
						<div class="h-full bg-primary transition-all" style="width: {pct}%"></div>
					</div>
				{/if}
			{:else if job.status === 'queued'}
				<div class="text-xs text-muted-foreground">Waiting in queue…</div>
			{:else if job.status === 'succeeded' && job.kind === 'user_scrape'}
				<div class="text-xs text-muted-foreground">Added to your library</div>
			{:else if job.status === 'succeeded' && job.kind === 'backup'}
				{@const summary = job.result_summary as BackupResultSummary | null}
				{#if summary?.deduped_against}
					<div class="text-xs text-muted-foreground">
						Re-confirmed existing dump (no new data)
					</div>
				{:else if typeof summary?.size_bytes === 'number'}
					<div class="text-xs text-muted-foreground">
						Backup ready ({formatBytes(summary.size_bytes)})
					</div>
				{/if}
			{:else if job.status === 'failed'}
				<!-- Wraps (up to three lines) rather than truncating: the reason a job failed is
				     the one thing the row is for. -->
				{@const error = describeError(job)}
				<div class="text-xs text-destructive line-clamp-3" title={error}>{error}</div>
			{/if}
		</div>
		{#if canRetry(job)}
			<button
				type="button"
				onclick={(e) => retryJob(job, e)}
				disabled={retryingUuid !== null}
				class="relative shrink-0 p-1 rounded hover:bg-muted transition disabled:opacity-50 disabled:cursor-not-allowed {cls.hitArea}"
				aria-label="Retry job"
			>
				<RefreshCw class="w-3.5 h-3.5 {retryingUuid === job.uuid ? 'animate-spin' : ''}" />
			</button>
		{:else if href}
			<ChevronRight class="w-4 h-4 mt-0.5 shrink-0 text-muted-foreground" />
		{/if}
	</div>
{/snippet}

<DropdownMenu.Root bind:open={dropdownOpen}>
	<DropdownMenu.Trigger
		class="relative w-9 h-9 rounded-full hover:bg-white/10 flex items-center justify-center transition"
		aria-label="Background jobs"
	>
		<Bell class="w-5 h-5 text-white" />
		{#if badgeCount > 0}
			<span class={cls.countBadge}>{badgeCount}</span>
		{/if}
	</DropdownMenu.Trigger>
	<!-- Opening focuses the panel, not bits-ui's default first tabbable: the rows are plain
	     links rather than menu items, so that default lands on the first finished row and
	     can draw its focus ring as if the user had tabbed there. `alignOffset` ends it under
	     the glyph rather than the button's invisible 36px circle, 8px further out. -->
	<DropdownMenu.Content
		bind:ref={contentRef}
		onOpenAutoFocus={(e) => {
			e.preventDefault();
			contentRef?.focus({ preventScroll: true });
		}}
		class="w-80 p-0 overflow-hidden"
		align="end"
		alignOffset={8}
	>
		{#if isAdmin && totalPending > 0}
			<a
				href="/admin?tab=curation"
				class="flex items-center gap-2 px-3 py-2 border-b hover:bg-primary/10 transition"
			>
				<Settings class="w-4 h-4 shrink-0 text-primary" />
				<div class="flex-1 min-w-0">
					<div class="text-sm font-medium text-card-foreground">Admin tasks</div>
					<div class="text-xs text-muted-foreground">
						{curationParts.join(', ')} pending
					</div>
				</div>
				<ChevronRight class="w-4 h-4 shrink-0 text-muted-foreground" />
			</a>
		{/if}
		{#if visibleJobs.length === 0}
			<div class="px-3 py-4 text-sm text-muted-foreground text-center">
				Currently no background jobs.
			</div>
		{:else}
			{#each displayedJobs as job (job.uuid)}
				{@const href = rowHref(job)}
				<!-- Succeeded scrape/backup rows are links (see rowHref); every
				     other row is a plain div. Split into two wrappers rather than
				     <svelte:element> so the anchor is a real interactive element
				     (no a11y role guesswork) and the div carries no click handler. -->
				{#if href}
					<a
						{href}
						onclick={() => (dropdownOpen = false)}
						class="block px-3 py-2 border-b last:border-b-0 hover:bg-primary/10 cursor-pointer transition"
					>
						{@render jobRow(job)}
					</a>
				{:else}
					<div class="px-3 py-2 border-b last:border-b-0">
						{@render jobRow(job)}
					</div>
				{/if}
			{/each}
			{#if hiddenCount > 0}
				<a
					href="/library/add"
					class="block px-3 py-2 text-xs text-center text-muted-foreground hover:text-primary hover:bg-muted/50 transition"
				>
					+{hiddenCount} more in your library activity
				</a>
			{/if}
		{/if}
	</DropdownMenu.Content>
</DropdownMenu.Root>
