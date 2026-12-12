<script lang="ts">
	import * as Card from '#lib/components/ui/card/index.ts';
	import { Badge } from '#lib/components/ui/badge/index.ts';
	import { formatSeason, resolveTitle, formatRelationType, formatMediaType, formatAiringStatus } from '#lib/utils/formatString.ts';
	import { buildDetailHref, type DetailHrefOptions } from '#lib/utils/navigation.ts';
	import { userSettings } from '#lib/stores/userSettings.ts';
	import SpoilerGuard from '#lib/components/SpoilerGuard.svelte';
	import WatchlistBookmarkIcon from '#lib/components/WatchlistBookmarkIcon.svelte';
	import { visibleMediaSet } from '#lib/stores/spoilerVisibility.ts';
	import { watchlistTags } from '#lib/stores/watchlist.ts';
	import ScrollRow from '#lib/components/ScrollRow.svelte';
	import * as cls from '#lib/styles/classes.ts';
	import type { MediaSibling } from '#lib/types/api.ts';

	let nameLanguage = $derived($userSettings?.name_language ?? 'english');

	interface Props {
		siblings: MediaSibling[];
		/** Index in the chronological sibling chain where the current media slots.
		 * 0 = before every sibling, siblings.length = after the last. */
		currentPosition: number;
		/** The page's origin, forwarded whole to each sibling. */
		origin?: DetailHrefOptions;
	}

	let { siblings, currentPosition, origin = {} }: Props = $props();

	let imgFailed = $state<Record<string, boolean>>({});

	// Scroll the "You are here" marker into the centre on mount so a long chain opens at
	// the current media instead of the far-left start. Browser clamps scrollLeft to
	// [0, max], so a marker near either end naturally falls back to flush-left/right.
	let scrollEl = $state<HTMLDivElement>();
	let hereEl = $state<HTMLDivElement>();
	let centered = false; // plain flag — center exactly once, don't fight user scrolling
	$effect(() => {
		if (centered || !scrollEl || !hereEl) return;
		centered = true;
		const c = scrollEl.getBoundingClientRect();
		const m = hereEl.getBoundingClientRect();
		scrollEl.scrollLeft += (m.left - c.left) - (scrollEl.clientWidth - hereEl.offsetWidth) / 2;
	});
</script>

{#snippet hereMarker()}
	<div
		bind:this={hereEl}
		role="separator"
		aria-label="Current media position in the chain"
		class="snap-start shrink-0 flex flex-col items-center justify-center gap-1 px-1"
	>
		<div class="w-0.5 flex-1 min-h-4 bg-primary/60"></div>
		<span class="rounded-full px-2 py-0.5 text-[10px] uppercase tracking-wider font-semibold text-primary-foreground bg-primary whitespace-nowrap">You are here</span>
		<div class="w-0.5 flex-1 min-h-4 bg-primary/60"></div>
	</div>
{/snippet}

<ScrollRow bind:scroller={scrollEl} class="gap-3">
	{#each siblings as sibling, i}
		{#if i === currentPosition}{@render hereMarker()}{/if}
		<a
			href={buildDetailHref('media', sibling.uuid, origin)}
			class="snap-start shrink-0 w-40 transition duration-200 transform hover:scale-[1.03]"
		>
			<Card.Root class="h-full {cls.cardGlass}">
				<Card.Content class="p-3 space-y-2">
					<div class="relative">
						<SpoilerGuard visible={$visibleMediaSet.has(sibling.uuid)} mode="image">
							{#if sibling.cover_image && !imgFailed[sibling.uuid]}
								<img
									src={sibling.cover_image}
									alt={`Cover of ${sibling.title}`}
									class="w-full h-24 object-cover rounded"
									loading="lazy"
									onerror={() => { imgFailed[sibling.uuid] = true; }}
								/>
							{:else}
								<div class="w-full h-24 bg-muted rounded flex items-center justify-center text-muted-foreground text-xs italic">
									No image
								</div>
							{/if}
						</SpoilerGuard>
						{#if $watchlistTags.get(sibling.uuid)}
							<!-- Overlaid top-right so it doesn't shift the title alignment below. -->
							<div class={cls.coverBookmark}>
								<WatchlistBookmarkIcon colors={[$watchlistTags.get(sibling.uuid)!.tag_color]} iconClass="size-3.5 block" />
							</div>
						{/if}
					</div>

					<p class="text-xs font-semibold text-card-foreground line-clamp-2 leading-tight">
						{resolveTitle(sibling.title, sibling.name_eng, sibling.name_jap, nameLanguage)}
					</p>

					<div class="flex flex-wrap gap-1">
						<Badge variant="secondary" class="text-[11px] px-1.5 py-0 {cls.badgeMediaTypeColor}">
							{formatMediaType(sibling.media_type)}
						</Badge>
						<Badge variant="secondary" class="text-[11px] px-1.5 py-0 {cls.badgeRelationTypeColor}">
							{formatRelationType(sibling.relation_type)}
						</Badge>
					</div>

					{@const season = formatSeason(sibling.anime_season_name, sibling.anime_season_year)}
					<p class="text-[11px] text-muted-foreground">
						{#if season}
							{season}
						{:else}
							{formatAiringStatus(sibling.airing_status, false)}
						{/if}
					</p>
				</Card.Content>
			</Card.Root>
		</a>
	{/each}
	{#if currentPosition === siblings.length}{@render hereMarker()}{/if}
</ScrollRow>
