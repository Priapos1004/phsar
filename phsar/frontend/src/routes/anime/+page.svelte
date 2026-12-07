<script lang="ts">
	import { page } from '$app/state';
	import { getContext } from 'svelte';
	import { api, ApiError } from '$lib/api';
	import { formatDuration, formatDecimalDigits, formatSeason, cleanDescription, airingStatusParts, formatEpisodeCount, isSeasonRange, resolveTitle, resolveSubtitles, decimalPlaces, roundScore, formatRelationType, formatMediaType } from '$lib/utils/formatString';
	import { buildDetailHref, detailOrigin, searchBySource, searchByStudio } from '$lib/utils/navigation';
	import * as Card from '$lib/components/ui/card';
	import { Badge } from '$lib/components/ui/badge';
	import { Button } from '$lib/components/ui/button';
	import { Checkbox } from '$lib/components/ui/checkbox';
	import * as Dialog from '$lib/components/ui/dialog';
	import { Star, Tv, Calendar, Film, Layers, X, ListChecks, BookmarkPlus, BookmarkX, Trash2, CheckCircle2 } from 'lucide-svelte';
	import * as cls from '$lib/styles/classes';
	import { userSettings } from '$lib/stores/userSettings';
	import type { AnimeDetail, AnimeMediaItem, AnimeRecommendation, RatingOut } from '$lib/types/api';
	import RatingsOverview from '$lib/components/RatingsOverview.svelte';
	import BulkRateDialog from '$lib/components/BulkRateDialog.svelte';
	import DeleteWatchHistoryToggle from '$lib/components/DeleteWatchHistoryToggle.svelte';
	import BackLink from '$lib/components/BackLink.svelte';
	import SearchLinks from '$lib/components/SearchLinks.svelte';
	import GenreBadges from '$lib/components/GenreBadges.svelte';
	import HeroScore from '$lib/components/HeroScore.svelte';
	import SpoilerGuard from '$lib/components/SpoilerGuard.svelte';
	import Tooltip from '$lib/components/Tooltip.svelte';
	import { refreshSpoilerVisibility } from '$lib/stores/spoilerVisibility';
	import { computeVisibleMediaUuids } from '$lib/utils/spoilerFrontier';
	import { MAIN_RELATIONS } from '$lib/utils/relations';
	import { watchlistTags, watchlistAnimeColors, refreshWatchlist } from '$lib/stores/watchlist';
	import { pushToast } from '$lib/stores/toast';
	import BulkWatchlistDialog from '$lib/components/BulkWatchlistDialog.svelte';
	import WatchlistBookmarkButton from '$lib/components/WatchlistBookmarkButton.svelte';
	import WatchlistBookmarkIcon from '$lib/components/WatchlistBookmarkIcon.svelte';
	import AnimeShare from '$lib/components/AnimeShare.svelte';
	import RecommendationDot from '$lib/components/RecommendationDot.svelte';
	import { invalidateRatingScores } from '$lib/stores/ratingScores';

	const getUserRole = getContext<() => string | null>('userRole');
	let nameLanguage = $derived($userSettings?.name_language ?? 'english');
	let ratingStep = $derived(parseFloat($userSettings?.rating_step ?? '0.5'));
	// Display decimals: at least enough for the step, or more if existing ratings need it
	let scoreDecimals = $derived.by(() => {
		const minDecimals = decimalPlaces(ratingStep);
		// roundScore first so one noisy legacy rating (5.3500000000000005 → 16 dp) can't
		// blow the whole column out to 16 decimals.
		const maxRatingDecimals = userRatingsList.reduce((max, r) =>
			Math.max(max, decimalPlaces(roundScore(r.rating))), 0);
		return Math.max(minDecimals, maxRatingDecimals);
	});

	let anime = $state<AnimeDetail | null>(null);
	let loading = $state(true);
	let error = $state('');
	let descriptionExpanded = $state(false);
	let descriptionEl = $state<HTMLElement | null>(null);
	let descriptionOverflows = $state(false);

	$effect(() => {
		const el = descriptionEl;
		if (!el) { descriptionOverflows = false; return; }
		if (descriptionExpanded) { descriptionOverflows = true; return; }
		let innerFrame = 0;
		const outerFrame = requestAnimationFrame(() => {
			innerFrame = requestAnimationFrame(() => {
				descriptionOverflows = el.scrollHeight - el.clientHeight > 2;
			});
		});
		return () => { cancelAnimationFrame(outerFrame); cancelAnimationFrame(innerFrame); };
	});
	let coverFailed = $state(false);
	let loadRequestId = 0;

	let userRatingsList = $state<RatingOut[]>([]);
	let userRatings = $derived(new Map(userRatingsList.map(r => [r.media_uuid, r.rating])));
	let selectMode = $state(false);
	let selectedUuids = $state<Set<string>>(new Set());

	let showRateDialog = $state(false);
	let showDeleteDialog = $state(false);
	let showWatchlistDialog = $state(false);
	let showWatchlistRemoveDialog = $state(false);
	let watchlistRemoving = $state(false);
	let watchlistRemoveError = $state('');

	// --- Anime-hero watchlist (aggregate over the anime's media) ---
	// One dialog for both gestures: empty → add the main media, listed → update the
	// whole anime's list/priority/note, with remove inside it.
	let heroAddOpen = $state(false);

	// Main = Main + AlternativeVersion (the story spine) — the app-wide MAIN_RELATIONS set.
	let mainMediaUuids = $derived(
		(anime?.media ?? [])
			.filter((m) => MAIN_RELATIONS.has(m.relation_type))
			.map((m) => m.uuid)
	);
	// The hero "include side stories" set is side stories ONLY — summaries/recaps aren't
	// relevant to a want-to-watch list (they retread what the main entries already cover),
	// so they belong to neither set and the bulk hero add never pulls them in. Summaries
	// stay individually addable via each media's own bookmark.
	let sideMediaUuids = $derived(
		(anime?.media ?? [])
			.filter((m) => m.relation_type === 'side_story')
			.map((m) => m.uuid)
	);
	let watchlistedInAnime = $derived(
		(anime?.media ?? []).map((m) => m.uuid).filter((u) => $watchlistTags.has(u))
	);
	let heroWatchlisted = $derived(watchlistedInAnime.length > 0);
	// Distinct tag colors across this anime's watchlisted media → solid or gradient fill.
	let heroColors = $derived(anime ? ($watchlistAnimeColors.get(anime.uuid) ?? []) : []);

	// Throws on failure: the dialog owns the busy + error rendering for its own button.
	async function handleHeroRemove() {
		await api.post('/watchlist/bulk-delete', { media_uuids: watchlistedInAnime });
		await refreshWatchlist();
		pushToast('Removed from watchlist', 'success');
	}

	let bulkDeleting = $state(false);
	let bulkDeleteError = $state('');
	let bulkDeleteHistory = $state(false);

	// A not-yet-aired media stays selectable (the selection also drives the bulk
	// watchlist), but it can't be rated — so bulk rating excludes it and warns.
	let notYetAiredUuids = $derived(
		new Set((anime?.media ?? []).filter(m => m.airing_status === 'Not yet aired').map(m => m.uuid))
	);
	let ratableUuids = $derived(new Set([...selectedUuids].filter(uuid => !notYetAiredUuids.has(uuid))));
	let excludedNotYetAired = $derived(selectedUuids.size - ratableUuids.size);

	let alreadyRatedCount = $derived(
		[...ratableUuids].filter(uuid => userRatings.has(uuid)).length
	);
	// Watchlisted media within the ratable subset — the bulk-rate dialog offers to remove
	// exactly these (rating a media ⇒ no longer "want to watch"). Scoped to ratable so a
	// not-yet-aired watchlisted member (excluded from the rating) isn't silently removed.
	let ratableWatchlistedCount = $derived(
		[...ratableUuids].filter(uuid => $watchlistTags.has(uuid)).length
	);

	// Selected media already on the watchlist — the bulk "Remove from watchlist" acts on
	// exactly these (the hero remove-all only clears the whole anime, not a subset).
	let selectedWatchlistedCount = $derived(
		[...selectedUuids].filter(uuid => $watchlistTags.has(uuid)).length
	);

	// Watch-history footprint of the current selection, surfaced in the bulk-delete dialog
	// so the user makes an informed keep-vs-erase choice instead of silently keeping.
	let selectedHistoryCount = $derived(
		userRatingsList.filter(r => selectedUuids.has(r.media_uuid) && r.watched_count > 0).length
	);
	let selectedRewatchedCount = $derived(
		userRatingsList.filter(r => selectedUuids.has(r.media_uuid) && r.watched_count > 1).length
	);
	// Built as an expression (not an inline {#if}) so the leading space survives Svelte's
	// static-text whitespace trimming.
	let rewatchedNote = $derived(
		selectedRewatchedCount > 0 ? ` (${selectedRewatchedCount} watched more than once)` : ''
	);

	let showNoteDialog = $state(false);
	let noteDialogMedia = $state('');

	let bulkRateDialog = $state<BulkRateDialog>();

	function openBulkRateDialog() {
		bulkRateDialog?.reset();
		showRateDialog = true;
	}

	function handleBulkRateSaved(results: RatingOut[], note: string) {
		showRateDialog = false;
		selectMode = false;
		selectedUuids = new Set();

		// Show which media got the note
		if (note) {
			const noteRating = results.find(r => r.note);
			if (noteRating) {
				const mediaItem = anime?.media.find(m => m.uuid === noteRating.media_uuid);
				noteDialogMedia = mediaItem ? resolveTitle(mediaItem.title, mediaItem.name_eng, mediaItem.name_jap, nameLanguage) : noteRating.media_title;
				showNoteDialog = true;
			}
		}

		refreshUserRatings();
		refreshSpoilerVisibility();
	}

	function handleWatchlistBulkSaved() {
		// The dialog refreshes the watchlist store + closes itself; just exit select
		// mode so the row bookmarks reflect the change.
		selectMode = false;
		selectedUuids = new Set();
	}

	async function handleWatchlistBulkRemove() {
		watchlistRemoving = true;
		watchlistRemoveError = '';
		try {
			// bulk-delete silently skips media not on the watchlist, so sending the whole
			// selection removes exactly the watchlisted subset.
			await api.post('/watchlist/bulk-delete', { media_uuids: [...selectedUuids] });
			await refreshWatchlist();
			pushToast('Removed from watchlist', 'success');
			showWatchlistRemoveDialog = false;
			selectMode = false;
			selectedUuids = new Set();
		} catch (err) {
			watchlistRemoveError = err instanceof ApiError ? err.detail : 'Failed to remove from watchlist';
		} finally {
			watchlistRemoving = false;
		}
	}

	async function handleBulkDelete() {
		bulkDeleting = true;
		bulkDeleteError = '';

		try {
			const qs = bulkDeleteHistory ? '?delete_watch_history=true' : '';
			await api.post(`/ratings/bulk-delete${qs}`, { media_uuids: [...selectedUuids] });
			invalidateRatingScores();
			showDeleteDialog = false;
			selectMode = false;
			selectedUuids = new Set();
			await refreshUserRatings();
			refreshSpoilerVisibility();
		} catch (err) {
			bulkDeleteError = err instanceof ApiError ? err.detail : 'Failed to delete ratings';
		} finally {
			bulkDeleting = false;
		}
	}

	let isRestricted = $derived(getUserRole() === 'restricted_user');
	let origin = $derived(detailOrigin(page.url));

	// The hero's recommendation dot, read again when a rating or a listing of this anime changes
	// the ranking under it. A guest has no ranking, so no dot.
	let recommendation = $state<AnimeRecommendation | null>(null);
	let recommendationRequestId = 0;
	let listing = $derived(
		watchlistedInAnime.map((u) => `${u}:${$watchlistTags.get(u)?.tag_uuid}:${$watchlistTags.get(u)?.priority}`).join()
	);

	$effect(() => {
		const uuid = anime?.uuid;
		void userRatingsList;
		void listing;
		if (uuid && !isRestricted) loadRecommendation(uuid);
	});

	async function loadRecommendation(uuid: string) {
		const thisRequest = ++recommendationRequestId;
		try {
			const result = await api.get<AnimeRecommendation>(`/media/anime/${uuid}/recommendation`);
			if (thisRequest === recommendationRequestId) recommendation = result;
		} catch {
			// The dot explains the anime, it isn't the page: a failed read leaves it out.
		}
	}

	let cleanedDescription = $derived(anime?.description ? cleanDescription(anime.description) : null);

	// Spoiler frontier: compute which media within this anime are visible
	let ratedMediaUuids = $derived(new Set(userRatingsList.map(r => r.media_uuid)));
	let visibleMediaLocal = $derived(
		anime ? computeVisibleMediaUuids(anime.media, ratedMediaUuids) : new Set<string>()
	);

	// Only the Currently Airing badge can carry a qualifier, so every other branch
	// renders `main` alone — there is no joined form to keep.
	let statusParts = $derived(
		anime
			? airingStatusParts(anime.airing_status, anime.has_upcoming, anime.airing_until)
			: { main: '', upcoming: null }
	);

	let allSelected = $derived(anime ? selectedUuids.size === anime.media.length : false);
	let someSelected = $derived(selectedUuids.size > 0);

	$effect(() => {
		const uuid = page.url.searchParams.get('uuid');
		if (uuid) {
			loadAnime(uuid);
		} else {
			loading = false;
			error = 'No anime UUID provided';
		}
	});

	async function loadAnime(uuid: string) {
		const thisRequest = ++loadRequestId;
		loading = true;
		error = '';
		anime = null;
		userRatingsList = [];
		recommendation = null;
		coverFailed = false;
		selectMode = false;
		selectedUuids = new Set();

		try {
			const [animeResult, ratingsResult] = await Promise.allSettled([
				api.get<AnimeDetail>(`/media/anime/${uuid}`),
				api.get<RatingOut[]>(`/ratings/anime/${uuid}`),
			]);

			if (thisRequest !== loadRequestId) return;

			if (animeResult.status === 'rejected') throw animeResult.reason;
			anime = animeResult.value;

			if (ratingsResult.status === 'fulfilled') {
				userRatingsList = ratingsResult.value;
			}
			// 403/401 = not logged in or restricted — silently ignore
		} catch (err) {
			if (thisRequest !== loadRequestId) return;
			error = err instanceof ApiError ? err.detail : 'Failed to load anime';
		} finally {
			if (thisRequest === loadRequestId) loading = false;
		}
	}

	async function refreshUserRatings() {
		if (!anime) return;
		try {
			const ratings = await api.get<RatingOut[]>(`/ratings/anime/${anime.uuid}`);
			userRatingsList = ratings;
		} catch {
			// silently ignore — user may not be logged in
		}
	}

	function toggleSelectMode() {
		selectMode = !selectMode;
		if (!selectMode) selectedUuids = new Set();
	}

	function toggleMedia(uuid: string) {
		const next = new Set(selectedUuids);
		if (next.has(uuid)) next.delete(uuid);
		else next.add(uuid);
		selectedUuids = next;
	}

	function toggleAll() {
		if (!anime) return;
		if (allSelected) {
			selectedUuids = new Set();
		} else {
			selectedUuids = new Set(anime.media.map(m => m.uuid));
		}
	}

	function mediaHref(item: AnimeMediaItem): string {
		return buildDetailHref('media', item.uuid, origin);
	}

	function imgFailed(e: Event) {
		const img = e.target as HTMLImageElement;
		img.style.display = 'none';
		const placeholder = img.nextElementSibling as HTMLElement;
		if (placeholder) placeholder.style.display = 'flex';
	}

	let pageTitle = $derived(
		anime ? `${resolveTitle(anime.title, anime.name_eng, anime.name_jap, nameLanguage)} — Phsar` : 'Anime — Phsar'
	);
</script>

<svelte:head>
	<title>{pageTitle}</title>
</svelte:head>

<div class={`${cls.container} ${cls.sectionSpacing} py-4`}>
	{#if loading}
		<div class="flex justify-center py-20">
			<div class="animate-pulse text-muted-foreground">Loading...</div>
		</div>
	{:else if error}
		<div class="text-center text-destructive py-20">{error}</div>
	{:else if anime}
		<BackLink {origin} />

		<!-- Hero section -->
		<div class="relative rounded-xl overflow-hidden">
			{#if anime.cover_image && !coverFailed}
				<div class="absolute inset-0">
					<img
						src={anime.cover_image}
						alt=""
						class="w-full h-full object-cover scale-110 blur-2xl opacity-40"
						onerror={() => { coverFailed = true; }}
					/>
					<div class="absolute inset-0 bg-card/75 backdrop-blur-sm"></div>
				</div>
			{:else}
				<div class="absolute inset-0 bg-card/85"></div>
			{/if}

			<div class={cls.heroBody}>
				<div class="shrink-0 flex flex-col items-center md:items-start">
					{#if anime.cover_image && !coverFailed}
						<img
							src={anime.cover_image}
							alt={`Cover of ${anime.title}`}
							class="w-44 h-auto rounded-lg shadow-xl ring-1 ring-border"
							onerror={() => { coverFailed = true; }}
						/>
					{:else}
						<div class="w-44 h-64 bg-muted rounded-lg flex items-center justify-center text-muted-foreground italic">
							No image
						</div>
					{/if}
				</div>

				<div class="flex-1 space-y-4 min-w-0">
					<div class="flex items-start justify-between gap-4">
						<div class="min-w-0">
							<h1 class="text-2xl md:text-3xl font-bold text-card-foreground leading-tight">
								{resolveTitle(anime.title, anime.name_eng, anime.name_jap, nameLanguage)}
							</h1>
							{#if anime.airing_status === 'Currently Airing'}
								<!-- The qualifier is its own item so a wrap moves it whole, landing the
								     break before the `+` rather than inside the phrase. -->
								<span class="inline-flex flex-wrap items-center gap-x-1.5 gap-y-0.5 mt-1.5 px-2.5 py-1 rounded-md font-semibold bg-green-100 text-green-800 border border-green-200">
									<span class="w-2 h-2 rounded-full bg-green-500 animate-pulse"></span>
									<span>{statusParts.main}</span>
									{#if statusParts.upcoming}
										<span class="whitespace-nowrap">{statusParts.upcoming}</span>
									{/if}
								</span>
							{:else if anime.airing_status === 'Not yet aired'}
								<span class="inline-block mt-1.5 px-2.5 py-1 rounded-md font-semibold bg-yellow-100 text-yellow-800 border border-yellow-200">
									{statusParts.main}
								</span>
							{:else if anime.has_upcoming}
								<span class="inline-block mt-1.5 px-2.5 py-1 rounded-md font-semibold bg-blue-100 text-blue-800 border border-blue-200">
									{statusParts.main}
								</span>
							{:else}
								<span class="inline-block mt-1.5 px-2.5 py-1 rounded-md font-medium bg-muted text-muted-foreground">
									{statusParts.main}
								</span>
							{/if}
							{#if anime.is_finished}
								<Tooltip
									text="The story has concluded. Distinct from 'Finished Airing', which only means episodes stopped broadcasting — an anime can be finished airing but still have its story ongoing (e.g. an announced sequel or an unfinished manga adaptation)."
									class="inline-flex items-center gap-1.5 mt-1.5 ml-1.5 px-2.5 py-1 rounded-md font-semibold border {cls.badgeComplete}"
								>
									<CheckCircle2 class="size-3.5" />
									Story Complete
								</Tooltip>
							{/if}
							{#each resolveSubtitles(anime.title, anime.name_eng, anime.name_jap, nameLanguage) as subtitle, i}
								<p class="text-sm {i === 0 ? 'text-muted-foreground mt-1' : 'text-muted-foreground/70'}">{subtitle}</p>
							{/each}
						</div>

						<div class="flex shrink-0 items-start">
							<!-- Export this anime as an image to send in any messenger — your rating when
							     you have one, otherwise a plain info card, so an unrated anime (and every
							     guest, who can never rate) still has something to share. -->
							<AnimeShare {anime} ratings={userRatingsList} {ratingStep} {nameLanguage} />

							{#if recommendation}
								<RecommendationDot
									recommendation={recommendation.recommendation}
									notRanked={recommendation.not_ranked}
									side="bottom"
									class="flex size-10 shrink-0 items-center justify-center"
									dotClass="size-5"
								/>
							{/if}

							<!-- Anime-level watchlist bookmark — filled (theme primary, since an anime can
							     span multiple tags) when ≥1 of this anime's media is on the list. Click
							     adds all main media (optionally + side stories), or edits the whole
							     anime's list/priority/note. Restricted (guest) users see it
							     disabled (visible-but-inert) so they see what their own account could do. -->
							<WatchlistBookmarkButton
								colors={heroColors}
								tooltip={isRestricted
									? "Guest accounts can't use the watchlist"
									: heroWatchlisted
										? `${watchlistedInAnime.length} on your watchlist — click to edit`
										: 'Add this anime to your watchlist'}
								ariaLabel={heroWatchlisted ? 'Edit anime watchlist entry' : 'Add anime to watchlist'}
								onclick={() => (heroAddOpen = true)}
								disabled={isRestricted}
							/>
						</div>
					</div>

					{#if anime.avg_score !== null}
						<HeroScore
							score={anime.avg_score}
							votes={anime.avg_scored_by}
							votesLabel="ratings/media"
							hint="Average MyAnimeList community score across this anime's main entries — side stories and recaps are excluded — not from Phsar users."
							topPercent={anime.score_top_percent}
						/>
					{/if}

					<div class="flex flex-wrap gap-2">
						{#each anime.relation_types as rt}
							<Badge variant="secondary" class={cls.badgeRelationType}>{formatRelationType(rt.relation_type)}: {rt.count}</Badge>
						{/each}
						{#each anime.media_types as mt}
							<Badge variant="secondary" class={cls.badgeMediaType}>{formatMediaType(mt.media_type)}: {mt.count}</Badge>
						{/each}
						{#if anime.age_rating_numeric !== null}
							<Badge variant="secondary" class={cls.badgeAgeRating}>{anime.age_rating_numeric}+</Badge>
						{/if}
					</div>

					<GenreBadges genres={anime.genres} />

					<div class={cls.heroStats}>
						{#if anime.total_episodes !== null}
							<div class="flex items-center gap-2 text-card-foreground">
								<Tv class="size-4 text-primary shrink-0" />
								<span>{formatEpisodeCount(anime.total_episodes)}</span>
							</div>
						{/if}
						<div class="flex items-center gap-2 text-card-foreground">
							<Layers class="size-4 text-primary shrink-0" />
							<span>{anime.media.length} media</span>
						</div>
						{#if anime.season_start}
							{@const isRange = isSeasonRange(anime.season_start, anime.season_end)}
							<div class="flex items-start gap-2 text-card-foreground">
								<Calendar class="size-4 text-primary shrink-0 {isRange ? 'mt-0.5' : ''}" />
								{#if isRange}
									<div class="flex flex-col leading-tight">
										<span>{anime.season_start}</span>
										<span class="text-muted-foreground">{anime.season_end}</span>
									</div>
								{:else}
									<span>{anime.season_start}</span>
								{/if}
							</div>
						{/if}
						{#if anime.total_watch_time !== null}
							<div class="flex items-center gap-2 text-card-foreground">
								<Film class="size-4 text-primary shrink-0" />
								<span>{formatDuration(anime.total_watch_time)}</span>
							</div>
						{/if}
					</div>

					<SearchLinks label="Source" values={anime.original_sources} onSelect={searchBySource} />
					<SearchLinks label="Studio" values={anime.studios} onSelect={searchByStudio} />
				</div>
			</div>
		</div>

		<!-- Synopsis -->
		{#if cleanedDescription}
			<Card.Root class={cls.cardGlass}>
				<Card.Content>
					<h2 class="text-lg font-semibold text-card-foreground mb-2">Synopsis</h2>
					<div
						bind:this={descriptionEl}
						class="text-card-foreground leading-relaxed {descriptionExpanded ? '' : 'line-clamp-4'}"
					>
						{cleanedDescription}
					</div>
					{#if descriptionOverflows}
						<button
							class="text-primary hover:underline mt-1"
							onclick={() => (descriptionExpanded = !descriptionExpanded)}
						>
							{descriptionExpanded ? 'Show less' : 'Read more'}
						</button>
					{/if}
				</Card.Content>
			</Card.Root>
		{/if}

		{#if userRatingsList.length > 0 && anime}
			<RatingsOverview ratings={userRatingsList} media={anime.media} {scoreDecimals} {ratingStep} />
		{/if}

		<!-- Media table -->
		<Card.Root class={cls.cardGlass}>
			<Card.Content>
				<div class="flex items-center justify-between mb-4">
					<h2 class="text-lg font-semibold text-card-foreground">
						All Media ({anime.media.length})
					</h2>
					{#if !isRestricted}
						<button
							class="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg text-sm font-medium transition
								{selectMode ? 'bg-primary text-primary-foreground' : 'bg-muted text-muted-foreground hover:text-card-foreground'}"
							onclick={toggleSelectMode}
						>
							{#if selectMode}
								<X class="size-4" />
								Cancel
							{:else}
								<ListChecks class="size-4" />
								Select
							{/if}
						</button>
					{/if}
				</div>

				<!-- Floating action bar — slides in when items are selected -->
				{#if selectMode}
					<div class="flex flex-wrap items-center gap-x-3 gap-y-2 mb-4 px-3 py-2.5 rounded-lg bg-primary/10 border border-primary/20">
						<button
							class="flex items-center gap-1.5 text-sm font-medium text-card-foreground hover:text-primary transition"
							onclick={toggleAll}
						>
							<Checkbox checked={allSelected} />
							{allSelected ? 'Deselect all' : 'Select all'}
						</button>

						<div class="h-5 w-px bg-border"></div>

						<span class="text-sm text-muted-foreground">
							{selectedUuids.size} selected
						</span>

						{#if someSelected}
							<!-- After the count, left-aligned: wrapped, they start at the left edge (CSS
							     can't right-align only while they fit). On a phone they take a line of
							     their own; scrolling one line sideways would hide them behind a swipe. -->
							<div class="flex flex-wrap gap-2 max-sm:basis-full">
								<Button
									size="sm"
									disabled={isRestricted}
									onclick={openBulkRateDialog}
								>
									<Star class="size-3.5 mr-1.5" />
									Rate
								</Button>
								<Button
									size="sm"
									variant="secondary"
									onclick={() => { showWatchlistDialog = true; }}
								>
									<BookmarkPlus class="size-3.5 mr-1.5" />
									Watchlist
								</Button>
								{#if selectedWatchlistedCount > 0}
									<Button
										size="sm"
										variant="destructive"
										onclick={() => { watchlistRemoveError = ''; showWatchlistRemoveDialog = true; }}
									>
										<BookmarkX class="size-3.5 mr-1.5" />
										Remove from Watchlist
									</Button>
								{/if}
								{#if alreadyRatedCount > 0}
									<Button
										size="sm"
										variant="destructive"
										onclick={() => { bulkDeleteError = ''; bulkDeleteHistory = false; showDeleteDialog = true; }}
									>
										<Trash2 class="size-3.5 mr-1.5" />
										Delete Ratings
									</Button>
								{/if}
							</div>
						{/if}
					</div>
				{/if}

				<!-- Compact media rows -->
				<div class="divide-y divide-border rounded-lg border border-border overflow-hidden">
					{#each anime.media as item}
						{@const isSelected = selectedUuids.has(item.uuid)}
						{@const wlTag = $watchlistTags.get(item.uuid)}
						<!-- svelte-ignore a11y_no_noninteractive_tabindex -- role is always interactive (link or checkbox) -->
						<div
							class="flex items-center gap-3 px-3 py-2 transition
								{selectMode ? (isSelected ? 'bg-primary/8' : 'hover:bg-muted/50 cursor-pointer') : 'hover:bg-muted/50'}"
							onclick={() => {
								if (selectMode) toggleMedia(item.uuid);
								else window.location.href = mediaHref(item);
							}}
							role={selectMode ? 'checkbox' : 'link'}
							aria-checked={selectMode ? isSelected : undefined}
							tabindex={0}
							onkeydown={(e) => {
								if (e.key === 'Enter' || e.key === ' ') {
									e.preventDefault();
									if (selectMode) toggleMedia(item.uuid);
									else window.location.href = mediaHref(item);
								}
							}}
						>
							<!-- Checkbox / row number -->
							{#if selectMode}
								<div class="shrink-0 w-6 flex justify-center">
									<Checkbox checked={isSelected} />
								</div>
							{/if}

							<!-- Cover thumbnail -->
							<SpoilerGuard visible={visibleMediaLocal.has(item.uuid)} mode="image">
								{#if item.cover_image}
									<img
										src={item.cover_image}
										alt=""
										class="w-10 h-14 object-cover rounded shadow-sm shrink-0"
										loading="lazy"
										onerror={imgFailed}
									/>
									<div class="w-10 h-14 bg-muted rounded flex items-center justify-center text-muted-foreground text-xs shrink-0" style="display:none">
										?
									</div>
								{:else}
									<div class="w-10 h-14 bg-muted rounded flex items-center justify-center text-muted-foreground text-xs shrink-0">
										?
									</div>
								{/if}
							</SpoilerGuard>

							<!-- Title + badges -->
							<div class="flex-1 min-w-0">
								<p class="font-medium text-card-foreground line-clamp-2">
									{resolveTitle(item.title, item.name_eng, item.name_jap, nameLanguage)}
								</p>
								<div class="flex items-center gap-1.5 mt-0.5 flex-wrap">
									{#if wlTag}
										<WatchlistBookmarkIcon colors={[wlTag.tag_color]} iconClass="size-3.5" />
									{/if}
									<Badge variant="secondary" class={`${cls.badgeRelationTypeColor} text-xs px-1.5 py-0`}>{formatRelationType(item.relation_type)}</Badge>
									<Badge variant="secondary" class={`${cls.badgeMediaTypeColor} text-xs px-1.5 py-0`}>{formatMediaType(item.media_type)}</Badge>
									{#if item.episodes}
										<span class="text-xs text-muted-foreground">{formatEpisodeCount(item.episodes)}</span>
									{/if}
								</div>
							</div>

							<!-- Season -->
							<div class="hidden sm:block text-sm text-muted-foreground whitespace-nowrap">
								{formatSeason(item.anime_season_name, item.anime_season_year) ?? ''}
							</div>

							<!-- User rating -->
							<div class="text-sm text-card-foreground whitespace-nowrap w-12 text-right">
								{#if userRatings.has(item.uuid)}
									<span class="font-medium">{formatDecimalDigits(userRatings.get(item.uuid)!, scoreDecimals)}</span>
								{:else}
									<span class="text-muted-foreground">--</span>
								{/if}
							</div>

							<!-- Status indicator -->
							<div class="shrink-0 w-2">
								{#if item.airing_status === 'Currently Airing'}
									<Tooltip text="Currently Airing">
										{#snippet trigger(props)}
											<div {...props} class="w-2 h-2 rounded-full bg-green-500 animate-pulse cursor-help"></div>
										{/snippet}
									</Tooltip>
								{:else if item.airing_status === 'Not yet aired'}
									<Tooltip text="Not yet aired">
										{#snippet trigger(props)}
											<div {...props} class="w-2 h-2 rounded-full bg-yellow-500 cursor-help"></div>
										{/snippet}
									</Tooltip>
								{/if}
							</div>
						</div>
					{/each}
				</div>
			</Card.Content>
		</Card.Root>

		<!-- Bulk rating dialog -->
		<BulkRateDialog
			bind:this={bulkRateDialog}
			bind:open={showRateDialog}
			selectedUuids={ratableUuids}
			excludedNotYetAiredCount={excludedNotYetAired}
			{alreadyRatedCount}
			watchlistedCount={ratableWatchlistedCount}
			onSaved={handleBulkRateSaved}
			animeUuid={anime?.uuid}
			genres={anime?.genres}
			studios={anime?.studios}
			ageRatingNumeric={anime?.age_rating_numeric}
		/>

		<!-- Anime-hero. Empty: add all main media (optionally + side stories). Listed:
		     update those entries as a set, remove included — so a whole anime can change
		     list or priority without the per-media dialog. The optional side-story set is
		     add-only; an update acts on exactly what is already listed. -->
		<BulkWatchlistDialog
			bind:open={heroAddOpen}
			title="Add to watchlist"
			mediaUuids={heroWatchlisted ? watchlistedInAnime : mainMediaUuids}
			optionalMediaUuids={heroWatchlisted ? [] : sideMediaUuids}
			optionalLabel="Include side stories"
			animeUuid={anime.uuid}
			onRemove={handleHeroRemove}
		/>

		<!-- Media-table select-mode: add the selected media, or edit them when they are
		     already listed. No remove button — the action bar has its own. -->
		<BulkWatchlistDialog
			bind:open={showWatchlistDialog}
			title={`Add ${selectedUuids.size} to watchlist`}
			mediaUuids={[...selectedUuids]}
			animeUuid={anime.uuid}
			onSaved={handleWatchlistBulkSaved}
		/>

		<!-- Media-table select-mode: remove the selected watchlisted media (count = media) -->
		<Dialog.Root bind:open={showWatchlistRemoveDialog}>
			<Dialog.Content class="sm:max-w-md">
				<Dialog.Header>
					<Dialog.Title>Remove from watchlist?</Dialog.Title>
					<Dialog.Description>
						This removes {selectedWatchlistedCount} selected media from your watchlist.
					</Dialog.Description>
				</Dialog.Header>
				{#if watchlistRemoveError}
					<p class="text-destructive text-sm">{watchlistRemoveError}</p>
				{/if}
				<Dialog.Footer>
					<Button variant="secondary" onclick={() => (showWatchlistRemoveDialog = false)} disabled={watchlistRemoving}>
						Cancel
					</Button>
					<Button variant="destructive" onclick={handleWatchlistBulkRemove} disabled={watchlistRemoving}>
						{watchlistRemoving ? 'Removing…' : `Remove ${selectedWatchlistedCount}`}
					</Button>
				</Dialog.Footer>
			</Dialog.Content>
		</Dialog.Root>

		<!-- Note placement info dialog -->
		<Dialog.Root bind:open={showNoteDialog}>
			<Dialog.Content>
				<Dialog.Header>
					<Dialog.Title>Note Added</Dialog.Title>
					<Dialog.Description>
						Your note was added to: <span class="font-medium text-card-foreground">{noteDialogMedia}</span>
					</Dialog.Description>
				</Dialog.Header>
				<Dialog.Footer>
					<Button onclick={() => { showNoteDialog = false; }}>OK</Button>
				</Dialog.Footer>
			</Dialog.Content>
		</Dialog.Root>

		<!-- Bulk delete confirmation dialog -->
		<Dialog.Root bind:open={showDeleteDialog}>
			<Dialog.Content>
				<Dialog.Header>
					<Dialog.Title>Delete Ratings</Dialog.Title>
					<Dialog.Description>
						This will permanently delete {alreadyRatedCount} rating{alreadyRatedCount !== 1 ? 's' : ''} from the selected media. This cannot be undone.
					</Dialog.Description>
				</Dialog.Header>
				{#if selectedHistoryCount > 0}
					<DeleteWatchHistoryToggle
						bind:checked={bulkDeleteHistory}
						detail="{selectedHistoryCount} of the selected media {selectedHistoryCount === 1 ? 'has' : 'have'} recorded watches{rewatchedNote}."
					/>
				{/if}
				{#if bulkDeleteError}
					<p class="text-destructive text-sm">{bulkDeleteError}</p>
				{/if}
				<Dialog.Footer>
					<Button variant="secondary" onclick={() => { showDeleteDialog = false; }} disabled={bulkDeleting}>
						Cancel
					</Button>
					<Button variant="destructive" onclick={handleBulkDelete} disabled={bulkDeleting}>
						{bulkDeleting ? 'Deleting...' : 'Delete'}
					</Button>
				</Dialog.Footer>
			</Dialog.Content>
		</Dialog.Root>
	{/if}
</div>
