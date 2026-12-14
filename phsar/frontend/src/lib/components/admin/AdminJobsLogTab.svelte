<script lang="ts">
	import { untrack } from 'svelte';
	import { goto } from '$app/navigation';
	// Aliased: `page` is this component's own AdminJobsPage.
	import { page as appPage } from '$app/state';
	import { api, ApiError } from '#lib/api.ts';
	import { Button } from '#lib/components/ui/button/index.ts';
	import * as Card from '#lib/components/ui/card/index.ts';
	import * as Select from '#lib/components/ui/select/index.ts';
	import { Badge } from '#lib/components/ui/badge/index.ts';
	import { Label } from '#lib/components/ui/label/index.ts';
	import ChevronRight from '@lucide/svelte/icons/chevron-right';
	import { JOB_KIND_LABELS, SEASON_SWEEP_KINDS, formatJobDuration, formatJobKind, formatShortDateTime } from '#lib/utils/formatString.ts';
	import { STATUS_BADGE } from '#lib/utils/jobBadges.ts';
	import { deleteCandidatesRaised, hentaiRemoved, payloadSummary, probeAttachedMedia, refreshErrorTypes, refreshFailures, rowTintClass, unknownGenreTags, unknownMalValues } from '#lib/utils/jobSummary.ts';
	import { jobsFilter, sanitizeKind, sanitizeStatus } from '#lib/stores/adminJobsFilter.ts';
	import { consumeFocus, revealFocused } from '#lib/utils/scrollFocus.ts';
	import type { AdminJobResponse, AdminJobsPage, JobKind, JobStatus } from '#lib/types/api.ts';

	// The admin page eager-mounts every tab, so this component keeps running
	// while hidden. `visible` is what stops the timers below from polling on
	// behalf of a tab nobody is on. The initial + filter fetch stays ungated
	// on purpose — that one-off is what buys the instant tab switch the admin
	// page mounts eagerly for; a repeating request is not covered by that trade.
	//
	// It tracks the ADMIN tab only, not the browser tab: parked on Jobs Log in
	// a backgrounded window, this still polls (throttled by the browser, never
	// stopped). Closing that axis wants a shared document-visibility primitive
	// and should take JobBell with it, which polls on every page.
	let { visible = true }: { visible?: boolean } = $props();

	const PAGE_SIZE = 50;

	const KIND_OPTIONS: { value: '' | JobKind; label: string }[] = [
		{ value: '', label: 'All kinds' },
		...(Object.keys(JOB_KIND_LABELS) as JobKind[]).map((k) => ({ value: k, label: formatJobKind(k) })),
	];

	const STATUS_OPTIONS: { value: '' | JobStatus; label: string }[] = [
		{ value: '', label: 'All statuses' },
		{ value: 'queued', label: 'Queued' },
		{ value: 'running', label: 'Running' },
		{ value: 'succeeded', label: 'Succeeded' },
		{ value: 'failed', label: 'Failed' },
	];

	// The active filter lives in the `jobsFilter` module store (in-SPA memory)
	// so it survives admin tab switches and the job-detail round-trip without
	// touching the URL. These derived reads feed the Select UI + the fetch.
	// Which page is shown rides along for the same round-trip reason.
	let kindFilter = $derived($jobsFilter.kind);
	let statusFilter = $derived($jobsFilter.status);
	let currentPage = $derived($jobsFilter.page);
	let offset = $derived((currentPage - 1) * PAGE_SIZE);

	let page = $state<AdminJobsPage | null>(null);
	let loading = $state(true);
	let error = $state('');
	// Monotonic request id — a rapid filter-then-page click would let the
	// older response overwrite the newer one without this guard.
	let loadRequestId = 0;
	// The last load that settled while it was still the newest.
	let settledRequestId = 0;
	// When the last request went out, so the catch-up fetch below can tell a
	// detour that actually missed a poll tick from one that didn't. Plain
	// `let`, not `$state`: only ever read inside an effect that already
	// re-runs on its own dependencies, and making it reactive would retrigger
	// that effect on every load.
	let lastLoadStartedAt = 0;

	let totalPages = $derived(page ? Math.max(1, Math.ceil(page.total / PAGE_SIZE)) : 1);

	// `silent` (used by the live poll below) skips the loading spinner + the
	// error banner so a background refetch never flashes the skeleton, snaps
	// scroll, or blips a transient error over a good list — it only swaps in
	// fresh rows on success (same idea as BackupsCard's silent refresh).
	async function load(silent = false) {
		const thisRequest = ++loadRequestId;
		lastLoadStartedAt = Date.now();
		if (!silent) {
			loading = true;
			error = '';
		}
		try {
			const params = new URLSearchParams({
				limit: String(PAGE_SIZE),
				offset: String(offset),
			});
			if (kindFilter) params.set('kind', kindFilter);
			if (statusFilter) params.set('status', statusFilter);
			const result = await api.get<AdminJobsPage>('/admin/jobs', { params });
			if (thisRequest !== loadRequestId) return;
			page = result;
			error = '';
		} catch (err) {
			if (thisRequest !== loadRequestId) return;
			if (!silent) error = err instanceof ApiError ? err.detail : 'Failed to load jobs';
		} finally {
			// An older load settling last must neither clear a newer manual load's spinner
			// nor shut the poll's gate with nothing left out to reopen it.
			if (thisRequest === loadRequestId) {
				loading = false;
				settledRequestId = thisRequest;
			}
		}
	}

	// A tick skips while the newest load is still out. Without the skip, a load slower
	// than the tick always has a newer one behind it, so the `loadRequestId` check drops
	// every answer and the list never updates. Keyed on the newest load, not on every one,
	// so one that hangs holds the poll only until it times out (api.ts) or a later load answers.
	function poll() {
		if (settledRequestId === loadRequestId) void load(true);
	}

	// Re-fetch whenever the filter or the page changes — both live in the one store
	// now (covers the initial load too — effects run once on mount).
	$effect(() => {
		void $jobsFilter;
		void load();
	});

	// Filter changes always reset to page 1 — keeping a stale offset on a
	// narrower filter would strand the admin past the result tail.
	function setKindFilter(v: string) {
		jobsFilter.set({ kind: sanitizeKind(v), status: statusFilter, page: 1 });
	}
	function setStatusFilter(v: string) {
		jobsFilter.set({ kind: kindFilter, status: sanitizeStatus(v), page: 1 });
	}
	function gotoPage(newPage: number) {
		jobsFilter.update((f) => ({ ...f, page: newPage }));
	}

	// Centre the row a `← Jobs Log` link came from, once the first page settles.
	// Fires once — a poll refresh must not yank the admin's scroll back.
	let revealed = false;
	$effect(() => {
		if (revealed || loading || !page) return;
		revealed = true;
		revealFocused(consumeFocus(appPage.url));
	});

	// Carry the response total alongside the rows so the renderer can surface
	// truncation honestly if a sweep ever exceeds CHILDREN_LIMIT.
	const CHILDREN_LIMIT = 500;
	type ChildrenState = { items: AdminJobResponse[]; total: number } | 'loading' | { error: string };
	let childrenByParent = $state<Record<string, ChildrenState>>({});
	let expandedUuids = $state<Set<string>>(new Set());

	function isLoaded(s: ChildrenState | undefined): s is { items: AdminJobResponse[]; total: number } {
		return typeof s === 'object' && s !== null && 'items' in s;
	}

	async function toggleExpand(parentUuid: string) {
		const next = new Set(expandedUuids);
		if (next.has(parentUuid)) {
			next.delete(parentUuid);
			expandedUuids = next;
			return;
		}
		next.add(parentUuid);
		expandedUuids = next;
		if (isLoaded(childrenByParent[parentUuid])) return;
		childrenByParent = { ...childrenByParent, [parentUuid]: 'loading' };
		try {
			const resp = await api.get<AdminJobsPage>('/admin/jobs', {
				params: { parent_uuid: parentUuid, limit: String(CHILDREN_LIMIT) },
			});
			childrenByParent = {
				...childrenByParent,
				[parentUuid]: { items: resp.items, total: resp.total },
			};
		} catch (err) {
			childrenByParent = {
				...childrenByParent,
				[parentUuid]: { error: err instanceof ApiError ? err.detail : 'Failed to load children' },
			};
		}
	}

	// `now` ticks while any row is running so the Duration column updates
	// in place without a re-fetch. Quiet when nothing is running so we
	// don't burn render cycles on a stable Jobs Log view.
	let now = $state(Date.now());
	// Short-circuit: page items first (always ≤ PAGE_SIZE rows). Only
	// walk every loaded child set when no top-level row is running —
	// otherwise we'd re-scan hundreds of children per second tick.
	let hasRunning = $derived.by(() => {
		if ((page?.items ?? []).some((r) => r.status === 'running')) return true;
		return Object.values(childrenByParent).some(
			(s) => isLoaded(s) && s.items.some((r) => r.status === 'running'),
		);
	});
	$effect(() => {
		if (!hasRunning || !visible) return;
		const id = setInterval(() => (now = Date.now()), 1000);
		return () => clearInterval(id);
	});

	// Keep the list live without a manual refresh. Without this the tab only
	// loads on mount/filter change, so a row that was `running` at load froze
	// forever (its Duration ticked off a stale `finished_at: null` and only
	// corrected on navigate-away-and-back). Mirror the JobBell's cadence: a
	// fast poll while anything runs (Duration stays live + freezes on
	// completion), a slow idle poll otherwise (jobs started elsewhere — another
	// user, the bell — surface within ~30s). Same active/idle idea as the JobBell,
	// deliberately calmer here (3s vs the bell's 2s — a plain table needs no
	// sub-2s refresh). Silent, so no skeleton flash. The effect re-runs when
	// `hasRunning` flips, swapping the interval delay.
	// (Expanded seasonal-sweep children aren't live-refreshed — the top-level
	// list is the reported case.)
	// Runs only while this is the visible tab — see the `visible` prop above.
	//
	// Returning to the tab catches up on the ticks the stopped poll missed,
	// rather than waiting out a fresh interval on a list that is as stale as
	// the detour was long. Gated on elapsed time, not on the transition
	// itself: flicking through tabs would otherwise fetch on every return and
	// cost MORE than the ungated poll this replaced. `untrack` because
	// `load()` reads offset and the filters — tracking them here would tear
	// down and restart the interval on every page change.
	$effect(() => {
		if (!visible) return;
		const delay = hasRunning ? 3000 : 30000;
		if (Date.now() - lastLoadStartedAt >= delay) untrack(poll);
		const id = setInterval(poll, delay);
		return () => clearInterval(id);
	});

	function rowDuration(row: AdminJobResponse): string {
		return formatJobDuration(row.started_at, row.finished_at, now);
	}

	// A row is clickable when its detail page has more to show than the row itself. A v1
	// sweep row would land on a "predates the rework" notice.
	function isClickableJob(row: AdminJobResponse): boolean {
		return (row.kind === 'update_sweep' && row.version >= 2) || row.kind === 'recommender_refresh';
	}

	function clickableNavProps(uuid: string) {
		const go = () => void goto(`/admin/jobs?uuid=${uuid}`);
		return {
			role: 'link',
			tabindex: 0,
			onclick: go,
			onkeydown: (e: KeyboardEvent) => { if (e.key === 'Enter') go(); },
		};
	}

</script>

<Card.Root>
	<Card.Header>
		<h2 class="text-lg font-semibold text-card-foreground">Jobs log</h2>
	</Card.Header>
	<Card.Content class="space-y-4">
		<div class="flex flex-wrap items-end gap-3">
			<div class="space-y-1">
				<Label>Kind</Label>
				<Select.Root type="single" value={kindFilter} onValueChange={(v) => { if (v !== undefined) setKindFilter(v); }}>
					<Select.Trigger class="w-44">
						{KIND_OPTIONS.find(o => o.value === kindFilter)?.label}
					</Select.Trigger>
					<Select.Content>
						{#each KIND_OPTIONS as opt}
							<Select.Item value={opt.value}>{opt.label}</Select.Item>
						{/each}
					</Select.Content>
				</Select.Root>
			</div>
			<div class="space-y-1">
				<Label>Status</Label>
				<Select.Root type="single" value={statusFilter} onValueChange={(v) => { if (v !== undefined) setStatusFilter(v); }}>
					<Select.Trigger class="w-40">
						{STATUS_OPTIONS.find(o => o.value === statusFilter)?.label}
					</Select.Trigger>
					<Select.Content>
						{#each STATUS_OPTIONS as opt}
							<Select.Item value={opt.value}>{opt.label}</Select.Item>
						{/each}
					</Select.Content>
				</Select.Root>
			</div>
		</div>

		{#if error}
			<p class="text-destructive text-sm">{error}</p>
		{:else if loading && !page}
			<p class="text-muted-foreground text-sm">Loading jobs…</p>
		{:else if page}
			{#if page.items.length === 0}
				<p class="text-muted-foreground text-sm">No jobs match the current filters.</p>
			{:else}
				<div class="overflow-x-auto">
					<table class="w-full text-sm">
						<thead>
							<tr class="text-left text-xs uppercase tracking-wide text-muted-foreground border-b border-border">
								<th class="py-2 pr-2 font-medium w-6"></th>
								<th class="py-2 pr-3 font-medium">Created</th>
								<th class="py-2 pr-3 font-medium">Kind</th>
								<th class="py-2 pr-3 font-medium">Status</th>
								<th class="py-2 pr-3 font-medium">Duration</th>
								<th class="py-2 pr-3 font-medium">User</th>
								<th class="py-2 pr-3 font-medium">Detail</th>
							</tr>
						</thead>
						<tbody>
							{#each page.items as row (row.uuid)}
								{@const expanded = expandedUuids.has(row.uuid)}
								{@const expandable = SEASON_SWEEP_KINDS.has(row.kind)}
								{@const clickable = isClickableJob(row)}
								{@const unknownTags = unknownGenreTags(row)}
								{@const unknownMal = unknownMalValues(row)}
								{@const probeMedia = probeAttachedMedia(row)}
								{@const hentaiCount = hentaiRemoved(row)}
								{@const deleteCandidates = deleteCandidatesRaised(row)}
								{@const failedRankings = refreshFailures(row)}
								{@const summary = payloadSummary(row)}
								{@const errorTypes = refreshErrorTypes(row)}
								<tr
									data-focus-uuid={row.uuid}
									class="border-b border-border/50 align-top {clickable ? 'cursor-pointer hover:bg-muted/20 transition-colors' : ''} {rowTintClass(hentaiCount, unknownTags.length + unknownMal.length + failedRankings, probeMedia, deleteCandidates)}"
									{...(clickable ? clickableNavProps(row.uuid) : {})}
								>
									<td class="py-2 pr-2 w-6">
										{#if expandable}
											<button
												type="button"
												class="text-muted-foreground hover:text-card-foreground transition"
												aria-label={expanded ? 'Collapse children' : 'Expand children'}
												onclick={(e) => { e.stopPropagation(); void toggleExpand(row.uuid); }}
											>
												<ChevronRight class="size-4 transition-transform {expanded ? 'rotate-90' : ''}" />
											</button>
										{/if}
									</td>
									<td class="py-2 pr-3 text-card-foreground whitespace-nowrap">{formatShortDateTime(row.created_at)}</td>
									<td class="py-2 pr-3">
										<Badge variant="secondary" class="text-[11px]">{row.kind}</Badge>
									</td>
									<td class="py-2 pr-3">
										<Badge class="text-[11px] {STATUS_BADGE[row.status]}">{row.status}</Badge>
									</td>
									<td class="py-2 pr-3 text-card-foreground/80 whitespace-nowrap tabular-nums">
										{rowDuration(row)}
									</td>
									<td class="py-2 pr-3 text-card-foreground">
										{row.requested_by_username ?? 'system'}
									</td>
									<td class="py-2 pr-3 text-card-foreground/80 max-w-md">
										<!-- The summary leads on a failed row too, its error beneath it as
										     one more line: a stopped job's counts are half its story. -->
										{#if summary}
											<div class="truncate" title={summary}>{summary}</div>
										{/if}
										{#if row.status === 'failed' && row.error_message}
											<div class="text-xs font-medium text-destructive {summary ? 'mt-1' : ''}">{row.error_message}</div>
										{/if}
										{#if errorTypes.length > 0}
											<div class="mt-1 text-xs font-medium text-amber-300">⚠ {errorTypes.join(', ')}</div>
										{/if}
										{#if unknownTags.length > 0}
											<div class="mt-1 text-xs font-medium text-amber-300">
												⚠ New genre {unknownTags.length === 1 ? 'tag needs' : 'tags need'} seeding:
												<span class="font-mono">{unknownTags.join(', ')}</span>
											</div>
										{/if}
										{#if unknownMal.length > 0}
											<div class="mt-1 text-xs font-medium text-amber-300">
												⚠ MAL {unknownMal.length === 1 ? 'value needs' : 'values need'} an enum member:
												<span class="font-mono">{unknownMal.join(', ')}</span>
											</div>
										{/if}
										{#if probeMedia > 0}
											<div class="mt-1 text-xs font-medium text-blue-300">
												🔗 {probeMedia} media added via probing
											</div>
										{/if}
										{#if hentaiCount > 0}
											<div class="mt-1 text-xs font-medium text-rose-300">
												🚫 {hentaiCount} anime removed (Hentai)
											</div>
										{/if}
									</td>
								</tr>
								{#if expanded}
									{@const childState = childrenByParent[row.uuid]}
									{#if childState === 'loading'}
										<tr class="border-b border-border/30 bg-muted/10">
											<td></td>
											<td class="py-2 pr-3 text-xs text-muted-foreground italic" colspan="6">Loading children…</td>
										</tr>
									{:else if childState && !isLoaded(childState)}
										<tr class="border-b border-border/30 bg-muted/10">
											<td></td>
											<td class="py-2 pr-3 text-xs text-destructive" colspan="6">{childState.error}</td>
										</tr>
									{:else if isLoaded(childState) && childState.items.length === 0}
										<tr class="border-b border-border/30 bg-muted/10">
											<td></td>
											<td class="py-2 pr-3 text-xs text-muted-foreground italic" colspan="6">No child jobs were enqueued.</td>
										</tr>
									{:else if isLoaded(childState)}
										{#each childState.items as child (child.uuid)}
											{@const childClickable = isClickableJob(child)}
											{@const childFailed = child.status === 'failed' && !!child.error_message}
											{@const childDetail = childFailed ? child.error_message : payloadSummary(child)}
											<tr
												class="border-b border-border/30 bg-muted/10 align-top {childClickable ? 'cursor-pointer hover:bg-muted/30 transition-colors' : ''}"
												{...(childClickable ? clickableNavProps(child.uuid) : {})}
											>
												<td class="py-1.5 pr-2 border-l-2 border-primary/40"></td>
												<td class="py-1.5 pr-3 text-card-foreground whitespace-nowrap text-xs">{formatShortDateTime(child.created_at)}</td>
												<td class="py-1.5 pr-3">
													<Badge variant="secondary" class="text-[10px]">{child.kind}</Badge>
												</td>
												<td class="py-1.5 pr-3">
													<Badge class="text-[10px] {STATUS_BADGE[child.status]}">{child.status}</Badge>
												</td>
												<td class="py-1.5 pr-3 text-card-foreground/80 whitespace-nowrap tabular-nums text-xs">
													{rowDuration(child)}
												</td>
												<td class="py-1.5 pr-3 text-card-foreground text-xs">
													{child.requested_by_username ?? 'system'}
												</td>
												<td class="py-1.5 pr-3 text-card-foreground/80 max-w-md truncate text-xs" title={childDetail}>
													{#if childFailed}
														<span class="text-destructive">{childDetail}</span>
													{:else}
														{childDetail}
													{/if}
												</td>
											</tr>
										{/each}
										{#if childState.total > childState.items.length}
											<tr class="border-b border-border/30 bg-muted/10">
												<td class="py-1.5 pr-2 border-l-2 border-primary/40"></td>
												<td class="py-1.5 pr-3 text-xs text-amber-400 italic" colspan="6">
													Showing {childState.items.length} of {childState.total} children — the rest are older than the {CHILDREN_LIMIT}-row cap.
												</td>
											</tr>
										{/if}
									{/if}
								{/if}
							{/each}
						</tbody>
					</table>
				</div>
			{/if}

			<div class="flex items-center justify-between text-sm text-muted-foreground">
				<span>
					{page.total === 0 ? '0' : `${offset + 1}–${Math.min(offset + page.items.length, page.total)}`} of {page.total}
				</span>
				<div class="flex items-center gap-2">
					<Button
						variant="secondary"
						size="sm"
						disabled={currentPage === 1 || loading}
						onclick={() => gotoPage(Math.max(1, currentPage - 1))}
					>
						Prev
					</Button>
					<span>Page {currentPage} of {totalPages}</span>
					<Button
						variant="secondary"
						size="sm"
						disabled={currentPage >= totalPages || loading}
						onclick={() => gotoPage(currentPage + 1)}
					>
						Next
					</Button>
				</div>
			</div>
		{/if}
	</Card.Content>
</Card.Root>
