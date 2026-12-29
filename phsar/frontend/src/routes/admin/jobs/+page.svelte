<script lang="ts">
	import { onMount, getContext } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, ApiError } from '#lib/api.ts';
	import { buildDetailHref } from '#lib/utils/navigation.ts';
	import { isRatingField, resolveTitle } from '#lib/utils/formatString.ts';
	import { sortMediaChanges, staticFieldCount } from '#lib/utils/mediaChangeSort.ts';
	import { refreshFailures } from '#lib/utils/jobSummary.ts';
	import { userSettings } from '#lib/stores/userSettings.ts';
	import { Input } from '#lib/components/ui/input/index.ts';
	import * as Card from '#lib/components/ui/card/index.ts';
	import JobDetailHeader from '#lib/components/admin/JobDetailHeader.svelte';
	import Tooltip from '#lib/components/Tooltip.svelte';
	import JobDetailCounters from '#lib/components/admin/JobDetailCounters.svelte';
	import MediaChangeCard from '#lib/components/admin/MediaChangeCard.svelte';
	import AnimeUmbrellaCard from '#lib/components/admin/AnimeUmbrellaCard.svelte';
	import Notice from '#lib/components/Notice.svelte';
	import RecommenderDriftTable from '#lib/components/admin/RecommenderDriftTable.svelte';
	import RecommenderPriorsTable from '#lib/components/admin/RecommenderPriorsTable.svelte';
	import RecommenderWatchThrough from '#lib/components/admin/RecommenderWatchThrough.svelte';
	import * as cls from '#lib/styles/classes.ts';
	import type {
		AdminJobResponse,
		RecommenderRefreshSummary,
		UpdateSweepResultSummary,
		UpdateSweepMediaChange,
		UpdateSweepStep1Failure,
	} from '#lib/types/api.ts';

	const getUserRole = getContext<() => string | null>('userRole');

	let uuid = $derived(page.url.searchParams.get('uuid') ?? '');
	let job = $state<AdminJobResponse | null>(null);
	let loading = $state(true);
	let error = $state('');

	async function load() {
		if (!uuid) {
			error = 'No job UUID provided';
			loading = false;
			return;
		}
		loading = true;
		error = '';
		try {
			job = await api.get<AdminJobResponse>('/admin/jobs/detail', { params: { job_uuid: uuid } });
		} catch (err) {
			error = err instanceof ApiError ? err.detail : 'Failed to load job';
			job = null;
		} finally {
			loading = false;
		}
	}

	onMount(() => {
		if (getUserRole() !== 'admin') {
			void goto('/');
			return;
		}
		void load();
	});

	// Reload when `?uuid=` changes (e.g. clicking a parent-job link).
	$effect(() => {
		if (uuid && job && job.uuid !== uuid) void load();
	});

	// Render every title (failures, attachments, changes) in the admin's
	// settings name language — same resolveTitle pattern as MediaChangeCard.
	let nameLanguage = $derived($userSettings?.name_language ?? 'english');

	type Filter = 'all' | 'dynamic' | 'rating' | 'static' | 'drift';
	let filter = $state<Filter>('all');
	let search = $state('');

	let refresh = $derived(
		job?.kind === 'recommender_refresh' ? ((job.result_summary ?? null) as RecommenderRefreshSummary | null) : null,
	);

	let v2Summary = $derived.by(() => {
		if (!job || job.kind !== 'update_sweep' || job.version < 2) return null;
		return (job.result_summary ?? null) as UpdateSweepResultSummary | null;
	});

	// v5 progress is media-grained: items_done = refreshed media, so the
	// items gap (items_total - items_done) is the media belonging to anime
	// whose step-1 refresh failed. Probe failures don't create a gap (their
	// media committed in step 1) — they surface via the Failed-probe card.
	let step1Failed = $derived(v2Summary?.counters?.step1_failed ?? 0);
	let probeFailed = $derived(v2Summary?.counters?.probe_failed ?? 0);

	let visibleMediaChanges = $derived.by(() => {
		const all = v2Summary?.media_changes ?? [];
		const q = search.trim().toLowerCase();
		// Most-substantial-first via `sortMediaChanges` (see util) instead of
		// raw sweep-due order.
		const filtered = all.filter((m: UpdateSweepMediaChange) => {
			if (filter === 'dynamic' && !m.dynamic.some((d) => !isRatingField(d.field))) return false;
			if (filter === 'rating' && !m.dynamic.some((d) => isRatingField(d.field))) return false;
			if (filter === 'static' && staticFieldCount(m) === 0) return false;
			if (filter === 'drift' && !m.genre_drift && !m.studio_drift) return false;
			if (!q) return true;
			// Match across romaji + name_eng + name_jap so an admin
			// searching the title they prefer in their settings still
			// hits rows whose canonical title is the other language.
			const haystacks = [
				m.anime_title, m.anime_name_eng, m.anime_name_jap,
				m.media_title, m.media_name_eng, m.media_name_jap,
				String(m.media_mal_id),
			];
			return haystacks.some((h) => h?.toLowerCase().includes(q));
		});
		return sortMediaChanges(filtered, nameLanguage);
	});

	const FILTER_CHIPS: { key: Filter; label: string; tooltip: string }[] = [
		{ key: 'all', label: 'All', tooltip: 'Show every media row that changed.' },
		{
			key: 'dynamic',
			label: 'Dynamic (no rating)',
			tooltip: 'Volatile fields excluding score / scored_by: episodes, airing_status, aired_to, aired_to_year.',
		},
		{
			key: 'rating',
			label: 'Rating only',
			tooltip: 'score and scored_by — usually noisy nightly drift on popular anime.',
		},
		{
			key: 'static',
			label: 'Static only',
			tooltip: 'Metadata fields MAL changes rarely: title, name_eng, name_jap, other_names, description, cover_image, age_rating, original_source — plus MAL codes with no enum member.',
		},
		{
			key: 'drift',
			label: 'Has genre/studio drift',
			tooltip: 'Media where the genre or studio M2M set changed.',
		},
	];
</script>

<svelte:head>
	<title>Job {uuid.slice(0, 8)} — Phsar</title>
</svelte:head>

<div class="{cls.pageWidth} space-y-6">
	{#if loading && !job}
		<p class="text-muted-foreground text-sm">Loading job…</p>
	{:else if error}
		<Notice>
			<p>{error}</p>
		</Notice>
	{:else if job}
		<JobDetailHeader {job} />

		{#if job.kind === 'update_sweep'}
			{#if v2Summary?.counters}
				<JobDetailCounters
					counters={v2Summary.counters}
					version={job.version}
					merge_detect_failed={v2Summary.merge_detect_failed}
					cache_recompute_failed={v2Summary.cache_recompute_failed}
				/>
				{#if job.items_total != null && job.items_done < job.items_total}
					<Notice>
						{#if job.version >= 5}
							<!-- v5: media-grained progress. The gap is every selected media
							     that wasn't refreshed, and it has more than one cause — a
							     failed step-1 refresh, a MAL 404, an anime removed mid-sweep.
							     Each owns a card below that says whether it retries, so the
							     notice only sizes the gap rather than naming causes it would
							     fall behind on. Probe failures never widen it: their media
							     committed. -->
							<p>
								Refreshed <strong>{job.items_done}</strong> of
								<strong>{job.items_total}</strong> due media —
								{job.items_total - job.items_done} selected but not refreshed.
								The cards below account for them.
							</p>
						{:else}
							<p>
								Processed <strong>{job.items_done}</strong> of
								<strong>{job.items_total}</strong> selected anime —
								{job.items_total - job.items_done} not fully advanced
								{#if step1Failed > 0 || probeFailed > 0}
									({step1Failed} failed refresh{#if probeFailed > 0}, {probeFailed} failed relations probe{/if}).
									{#if step1Failed > 0}See “Failed refresh” below; {/if}all retry next sweep.
								{:else}.{/if}
							</p>
						{/if}
					</Notice>
				{/if}
			{:else if job.status !== 'failed' && job.version < 2}
				<!-- Suppressed on failed jobs because the header already
				     renders error_message and the missing counters reflect
				     a crashed run, not an old schema. -->
				<Notice>
					<p>This sweep predates v0.14.5's per-media diff capture (job version {job.version}). Per-media diffs and the granular counters are not available; the row's payload summary on the Jobs Log is the full record.</p>
				</Notice>
			{/if}

			<!-- Shared row markup for the step-1 + step-2 failure lists; only the
			     card heading/description differ between the two.
			     Design decision: failure + attached links navigate in the SAME
			     tab and carry a `from: 'job'` origin so the detail page shows a
			     "Back to job" button (propagated across anime↔media hops). These
			     lists are short, so there's no scroll position worth preserving.
			     The Anime/Media *change* cards do the opposite — new tab, no
			     origin — because that list is long and an admin verifying one
			     row shouldn't lose their place. See MediaChangeCard. -->
			{#snippet failureRow(failure: UpdateSweepStep1Failure)}
				<div class="rounded-md border border-amber-500/40 bg-amber-500/5 p-3 text-sm">
					<div class="flex items-center justify-between gap-3 flex-wrap">
						<a href={buildDetailHref('anime', failure.anime_uuid, { from: 'job', job: uuid })} class="font-medium text-card-foreground hover:underline">
							{resolveTitle(failure.title, failure.name_eng, failure.name_jap, nameLanguage)}
						</a>
						{#if failure.error_category}
							<span class="text-[10px] uppercase tracking-wider text-amber-400">
								{failure.error_category}
							</span>
						{/if}
					</div>
					<p class="text-xs text-muted-foreground mt-1">{failure.error_message}</p>
					{#if failure.gone_media_mal_id}
						<!-- Gated on the field, not the version: v9+ rows carry their
						     404s in `gone_upstream` instead, so this never fires there
						     without needing to know the boundary. -->
						<a
							href="/admin?tab=curation"
							class="group mt-2 inline-flex items-center gap-1 text-xs font-medium text-violet-300"
						>
							<span aria-hidden="true">🗑</span>
							<span class="group-hover:underline">
								Gone from MAL — delete candidate raised. Review curation →
							</span>
						</a>
					{/if}
				</div>
			{/snippet}

			{#if v2Summary && (v2Summary.step1_failures?.length ?? 0) > 0}
				<Card.Root>
					<Card.Header>
						<h2 class="text-lg font-semibold text-card-foreground">
							Failed refresh ({v2Summary.step1_failures?.length})
						</h2>
						<p class="text-sm text-muted-foreground">
							Anime selected by the sweep but skipped because the MAL refresh raised.
							They keep their old <code>last_checked_at</code> so the next sweep retries
							them — except a 404, which means MAL deleted the entry: that one raises a
							delete candidate and backs off instead of retrying nightly forever.
						</p>
					</Card.Header>
					<Card.Content>
						<!-- The heading (N) is the total. -->
						<div class="space-y-2 {cls.scrollList}">
							{#each v2Summary.step1_failures ?? [] as failure (failure.anime_uuid)}
								{@render failureRow(failure)}
							{/each}
						</div>
					</Card.Content>
				</Card.Root>
			{/if}

			{#if v2Summary && (v2Summary.probe_failures?.length ?? 0) > 0}
				<Card.Root>
					<Card.Header>
						<h2 class="text-lg font-semibold text-card-foreground">
							Failed probe ({v2Summary.probe_failures?.length})
						</h2>
						<p class="text-sm text-muted-foreground">
							Anime whose step-2 relations probe raised. The step-1 field-diff work was
							preserved and <code>AnimeFreshness</code> left unchanged, so the next sweep retries them.
						</p>
					</Card.Header>
					<Card.Content>
						<div class="space-y-2 {cls.scrollList}">
							{#each v2Summary.probe_failures ?? [] as failure (failure.anime_uuid)}
								{@render failureRow(failure)}
							{/each}
						</div>
					</Card.Content>
				</Card.Root>
			{/if}

			{#if v2Summary && (v2Summary.probe_attached_anime?.length ?? 0) > 0}
				<Card.Root>
					<Card.Header>
						<h2 class="text-lg font-semibold text-card-foreground">
							Attached via probe ({v2Summary.probe_attached_anime?.length})
						</h2>
						<p class="text-sm text-muted-foreground">
							Anime whose step-2 relations probe pulled in newly-discovered media this run.
						</p>
					</Card.Header>
					<Card.Content>
						<div class="space-y-2 {cls.scrollList}">
							{#each v2Summary.probe_attached_anime ?? [] as attached (attached.anime_uuid)}
								<div class="rounded-md border border-blue-500/40 bg-blue-500/5 p-3 text-sm">
									<a
										href={buildDetailHref('anime', attached.anime_uuid, { from: 'job', job: uuid })}
										class="font-medium text-card-foreground hover:underline"
									>
										{resolveTitle(attached.title, attached.name_eng, attached.name_jap, nameLanguage)}
									</a>
									<ul class="mt-1 space-y-0.5">
										{#each attached.media as m (m.media_uuid)}
											<li>
												<a
													href={buildDetailHref('media', m.media_uuid, { from: 'job', job: uuid })}
													class="text-xs text-muted-foreground hover:text-card-foreground hover:underline"
												>
													+ {resolveTitle(m.title, m.name_eng, m.name_jap, nameLanguage)}
												</a>
											</li>
										{/each}
									</ul>
								</div>
							{/each}
						</div>
					</Card.Content>
				</Card.Root>
			{/if}

			{#if v2Summary && (v2Summary.hentai_removed?.length ?? 0) > 0}
				<Card.Root>
					<Card.Header>
						<h2 class="text-lg font-semibold text-card-foreground">
							Removed (Hentai) ({v2Summary.hentai_removed?.length})
						</h2>
						<p class="text-sm text-muted-foreground">
							Anime deleted this sweep because MAL reclassified them as Hentai. Their media
							MAL ids were blacklisted so a later scrape can't re-add them. Titles are not
							linked — the rows are gone from the catalog.
						</p>
					</Card.Header>
					<Card.Content>
						<div class="space-y-2 {cls.scrollList}">
							{#each v2Summary.hentai_removed ?? [] as removed (removed.anime_uuid)}
								<div class="rounded-md border border-rose-500/40 bg-rose-500/5 p-3 text-sm">
									<span class="font-medium text-card-foreground">
										{resolveTitle(removed.title, removed.name_eng, removed.name_jap, nameLanguage)}
									</span>
									<p class="mt-1 text-xs text-muted-foreground">
										Blacklisted mal_ids: {removed.mal_ids.join(', ')}
									</p>
								</div>
							{/each}
						</div>
					</Card.Content>
				</Card.Root>
			{/if}

			<!-- Sits beside "Removed (Hentai)": both report a row that left the
			     catalogue mid-sweep. Violet rather than rose, matching the Jobs Log
			     tint for delete candidates — rose reports something already carried
			     out, violet something still waiting on the admin. The media titles
			     link out (unlike the Hentai card's) because nothing is deleted yet:
			     the rows are still in the catalog for the admin to look at. -->
			{#if v2Summary && (v2Summary.gone_upstream?.length ?? 0) > 0}
				<Card.Root>
					<Card.Header>
						<h2 class="text-lg font-semibold text-card-foreground">
							Gone from MAL ({v2Summary.gone_upstream?.length})
						</h2>
						<p class="text-sm text-muted-foreground">
							These entries now 404 on MAL — deleted upstream. Each is queued for
							review and has stopped being re-checked nightly. Nothing has been
							deleted from the catalog.
						</p>
						<!-- Underline the label only: the emoji is decorative, and a struck
						     line through it reads as a rendering glitch rather than a link. -->
						<a
							href="/admin?tab=curation"
							class="group mt-2 inline-flex w-fit items-center gap-1 text-xs font-medium text-violet-300"
						>
							<span aria-hidden="true">🗑</span>
							<span class="group-hover:underline">Review curation →</span>
						</a>
					</Card.Header>
					<Card.Content>
						<div class="space-y-2 {cls.scrollList}">
							{#each v2Summary.gone_upstream ?? [] as gone (gone.media_uuid)}
								<div class="rounded-md border border-violet-500/40 bg-violet-500/5 p-3 text-sm">
									<div class="flex items-center justify-between gap-3 flex-wrap">
										<a
											href={buildDetailHref('media', gone.media_uuid, { from: 'job', job: uuid })}
											class="font-medium text-card-foreground hover:underline"
										>
											{resolveTitle(gone.media_title, gone.media_name_eng, gone.media_name_jap, nameLanguage)}
										</a>
										<span class="text-[10px] uppercase tracking-wider text-violet-300">
											mal {gone.media_mal_id}
										</span>
									</div>
									<p class="mt-1 text-xs text-muted-foreground">
										<a
											href={buildDetailHref('anime', gone.anime_uuid, { from: 'job', job: uuid })}
											class="hover:underline"
										>
											{resolveTitle(gone.anime_title, gone.anime_name_eng, gone.anime_name_jap, nameLanguage)}
										</a>
										{#if !gone.candidate_raised}
											· already reviewed — no new candidate
										{/if}
									</p>
								</div>
							{/each}
						</div>
					</Card.Content>
				</Card.Root>
			{/if}

			<!-- Anime changes sit ABOVE Media changes: a sweep produces a handful of anime
			     rows against 300+ media diffs, so the reverse order buries them past the
			     point anyone scrolls.

			     Every card on this page is gated on its data being PRESENT, never on
			     job.status. A sweep aborted by the circuit breaker stores the partial
			     summary it had gathered, so a failed job still renders real counters and
			     failure lists beside its error banner. A new card here follows the same
			     rule — gate it on its own field, not on the job having succeeded. -->
			{#if v2Summary?.anime_umbrella_changes?.length}
				{@const umbrellaChanges = v2Summary.anime_umbrella_changes}
				<Card.Root>
					<Card.Header>
						<h2 class="text-lg font-semibold text-card-foreground">
							Anime changes ({umbrellaChanges.length})
						</h2>
					</Card.Header>
					<Card.Content>
						<div class="space-y-3 {cls.scrollList}">
							{#each umbrellaChanges as change (change.anime_uuid)}
								<AnimeUmbrellaCard {change} />
							{/each}
						</div>
					</Card.Content>
				</Card.Root>
			{/if}

			{#if v2Summary && (v2Summary.media_changes?.length ?? 0) > 0}
				<Card.Root>
					<Card.Header class="space-y-2">
						<div class="flex items-center justify-between gap-3 flex-wrap">
							<h2 class="text-lg font-semibold text-card-foreground">Media changes</h2>
							<span class="text-xs text-muted-foreground">
								Showing {visibleMediaChanges.length} of {v2Summary.media_changes?.length ?? 0}
							</span>
						</div>
						<div class="flex flex-col gap-2 sm:flex-row sm:items-center">
							<Input
								bind:value={search}
								placeholder="Substring match on title or mal_id…"
								class="sm:w-72"
							/>
							<div class="flex gap-1 flex-wrap">
								{#each FILTER_CHIPS as chip (chip.key)}
									<Tooltip text={chip.tooltip}>
										{#snippet trigger(props)}
											<button
												{...props}
												type="button"
												class="px-2 py-1 rounded-full text-xs border transition-colors {filter === chip.key ? 'border-primary bg-primary/15 text-primary' : 'border-border text-muted-foreground hover:bg-muted/30'}"
												onclick={() => (filter = chip.key)}
											>
												{chip.label}
											</button>
										{/snippet}
									</Tooltip>
								{/each}
							</div>
						</div>
					</Card.Header>
					<Card.Content class="space-y-3">
						{#if visibleMediaChanges.length === 0}
							<p class="text-muted-foreground text-sm">No media changes match the current filter.</p>
						{:else}
							{#each visibleMediaChanges as change (change.media_uuid)}
								<MediaChangeCard {change} />
							{/each}
						{/if}
					</Card.Content>
				</Card.Root>
			{/if}

		{:else if job.kind === 'recommender_refresh'}
			{#if typeof refresh?.users === 'number'}
				{@const failed = refreshFailures(job)}
				{@const attempted = (refresh.refreshed ?? 0) + failed}
				<Card.Root>
					<Card.Header>
						<h2 class="text-lg font-semibold text-card-foreground">Users</h2>
					</Card.Header>
					<Card.Content>
						<dl class="grid grid-cols-3 gap-4">
							{#each [['Attempted', `${attempted} of ${refresh.users}`], ['Refreshed', refresh.refreshed ?? 0], ['Failed', failed]] as [label, value] (label)}
								<div class="rounded-md border border-border/60 bg-muted/10 p-3">
									<dt class="text-[10px] uppercase tracking-wider text-muted-foreground">{label}</dt>
									<dd class="text-xl font-semibold tabular-nums mt-1 text-card-foreground">{value}</dd>
								</div>
							{/each}
						</dl>
						{#if attempted < refresh.users}
							<p class="mt-4 text-xs text-amber-400">
								{refresh.users - attempted} not reached: the refresh stopped before them.
							</p>
						{/if}
					</Card.Content>
				</Card.Root>
			{:else if job.status !== 'failed'}
				<!-- A refresh that failed before it counted anyone has only its error, which the
				     header shows. -->
				<Notice>
					<p>The counts appear once the refresh has finished.</p>
				</Notice>
			{/if}
			<!-- The audit, v2 on. -->
			{#if refresh?.drift}
				<Card.Root>
					<Card.Header>
						<h2 class="text-lg font-semibold text-card-foreground">Drift</h2>
						<p class="text-sm text-muted-foreground">Each ranking against the one it replaced.</p>
					</Card.Header>
					<Card.Content><RecommenderDriftTable drift={refresh.drift} /></Card.Content>
				</Card.Root>
			{/if}
			{#if refresh?.watch_through}
				<Card.Root>
					<Card.Header><h2 class="text-lg font-semibold text-card-foreground">Watch-through</h2></Card.Header>
					<Card.Content><RecommenderWatchThrough watch={refresh.watch_through} /></Card.Content>
				</Card.Root>
			{/if}
			{#if refresh?.priors}
				<Card.Root>
					<Card.Header><h2 class="text-lg font-semibold text-card-foreground">Priors check</h2></Card.Header>
					<Card.Content><RecommenderPriorsTable priors={refresh.priors} /></Card.Content>
				</Card.Root>
			{/if}
			{#if refresh?.failed_users?.length}
				{@const failedUsers = refresh.failed_users}
				<Card.Root>
					<Card.Header>
						<h2 class="text-lg font-semibold text-card-foreground">
							Failed rankings ({failedUsers.length})
						</h2>
						<p class="text-sm text-muted-foreground">
							Users whose refresh failed, by uuid, at the line it failed on. A failed replay keeps
							the ranking it had, which their next search and the next night's refresh try again; a
							failed audit keeps the new one.
						</p>
					</Card.Header>
					<Card.Content>
						<div class="space-y-2 {cls.scrollList}">
							{#each failedUsers as failure (failure.user_uuid)}
								<div class="rounded-md border border-amber-500/40 bg-amber-500/5 p-3 text-sm">
									<div class="flex items-center justify-between gap-3 flex-wrap">
										<span class="font-mono text-xs text-card-foreground">{failure.user_uuid}</span>
										<span class="font-mono text-[11px] text-amber-400">{failure.at}</span>
									</div>
									<p class="mt-1 text-xs text-muted-foreground wrap-anywhere">{failure.error}</p>
								</div>
							{/each}
						</div>
					</Card.Content>
				</Card.Root>
			{/if}
		{:else}
			<!-- Any other kind: the header is the full story. -->
			<Notice>
				<p>This job kind doesn't carry a per-media diff. The Jobs Log row already shows everything captured for {job.kind}.</p>
			</Notice>
		{/if}
	{/if}
</div>
