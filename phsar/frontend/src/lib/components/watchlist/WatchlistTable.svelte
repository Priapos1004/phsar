<script lang="ts">
	import ArrowUp from '@lucide/svelte/icons/arrow-up';
	import ArrowDown from '@lucide/svelte/icons/arrow-down';
	import StickyNote from '@lucide/svelte/icons/sticky-note';
	import { formatShortDate } from '#lib/utils/formatString.ts';
	import { rowClickNavigate } from '#lib/utils/navigation.ts';
	import { priorityLabel, PRIORITY_ACCENT, tagGradient, joinNoteTexts, READY_BADGE } from '#lib/utils/watchlist.ts';
	import Tooltip from '#lib/components/Tooltip.svelte';
	import WatchlistTooltipBody from '#lib/components/WatchlistTooltipBody.svelte';
	import * as cls from '#lib/styles/classes.ts';
	import { watchtimeDisplay, type WatchlistRow, type WatchlistSortKey } from '#lib/utils/watchlistStats.ts';

	interface Props {
		rows: WatchlistRow[];
		sort: WatchlistSortKey;
		sortDir: 'asc' | 'desc';
		onSort: (key: WatchlistSortKey) => void;
	}

	let { rows, sort, sortDir, onSort }: Props = $props();

	// Every column at every width, as RatingsTable (the why is there). Title takes the slack (w-full) so the fixed right-hand columns hold position
	// when the grain toggles; Note is fixed-width for the same reason (its icon vs icon+count must not
	// resize the column). Note sorts by noteCount (media: noted-first; anime: highest first).
	const COLS: { key: WatchlistSortKey; label: string; align: 'left' | 'right' | 'center'; width?: string }[] = [
		{ key: 'title', label: 'Title', align: 'left', width: 'w-full' },
		{ key: 'priority', label: 'Priority', align: 'center' },
		// Time earns a column where the readiness pill did not (see its note below): it is
		// populated at BOTH grains, so it never empties out or shifts the columns beside it.
		{ key: 'time', label: 'Time', align: 'right' },
		{ key: 'note', label: 'Note', align: 'center', width: 'w-16' },
		{ key: 'date', label: 'Added', align: 'right' },
	];
	const alignClass = { left: 'text-left', right: 'text-right', center: 'text-center' } as const;

</script>

<div class="overflow-x-auto rounded-xl border border-border {cls.cardGlass}">
	<table class="w-full text-sm">
		<thead>
			<tr class="text-muted-foreground border-b border-border bg-muted/30">
				<th class="font-medium px-3 py-2.5 text-left w-8"></th>
				{#each COLS as col (col.key)}
					<th class="font-medium px-3 py-2.5 {alignClass[col.align]} {col.width ?? ''}">
						<button class="inline-flex items-center gap-1 hover:text-card-foreground transition-colors" onclick={() => onSort(col.key)}>
							{col.label}
							{#if sort === col.key}
								{#if sortDir === 'asc'}<ArrowUp class="size-3" />{:else}<ArrowDown class="size-3" />{/if}
							{/if}
						</button>
					</th>
				{/each}
			</tr>
		</thead>
		<tbody>
			{#each rows as row (row.key)}
				{@const badge = row.readyStatus ? READY_BADGE[row.readyStatus] : undefined}
				{@const watch = watchtimeDisplay(row.watchSeconds, row.watchPartial)}
				<!-- svelte-ignore a11y_click_events_have_key_events a11y_no_static_element_interactions -->
				<tr data-focus-uuid={row.detailUuid} class="group border-b border-border/60 last:border-0 hover:bg-muted/40 transition-colors cursor-pointer" onclick={(e) => rowClickNavigate(e, row.href)}>
					<td class="px-3 py-2">
						<Tooltip>
							{#snippet content()}<WatchlistTooltipBody lists={row.lists} />{/snippet}
							<span class="block size-3.5 rounded-full" style="background:{tagGradient(row.colors)}"></span>
						</Tooltip>
					</td>
					<!-- The title cell as RatingsTable's (min width, gaps as right margins). -->
					<td class="px-3 py-2 min-w-36">
						<a href={row.href} class="mr-1.5 text-card-foreground group-hover:text-primary font-medium">{row.title}</a>
						{#if row.subtitle}<span class="mr-1.5 text-xs text-muted-foreground">{row.subtitle}</span>{/if}
						{#if row.mainSide}<span class="mr-1.5 text-xs text-muted-foreground whitespace-nowrap">({row.mainSide})</span>{/if}
						<!-- Inline rather than its own column: a Ready column would be blank at media
						     grain and would move the fixed right-hand columns, which the note above
						     keeps still across a grain toggle. -->
						{#if badge}
							<!-- On the trigger span itself, for the reason given in WatchlistCard. -->
							<Tooltip text={badge.title} class="inline-block align-middle {cls.readyPill} {badge.class}">
								{badge.label}
							</Tooltip>
						{/if}
					</td>
					<td class="px-3 py-2 text-center whitespace-nowrap font-medium {PRIORITY_ACCENT[row.priority].text}">
						{priorityLabel(row.priority)}
					</td>
					<!-- Tinted text, not the card's pill: a pill is only as wide as its own text, so
					     a column of them tears along the aligned edge. Same band, same source. -->
					<td class="px-3 py-2 text-right whitespace-nowrap font-medium {watch.text}">
						{#if watch.hint}
							<Tooltip text={watch.hint}>{watch.label}</Tooltip>
						{:else}
							{watch.label}
						{/if}
					</td>
					<td class="px-3 py-2 text-center">
						{#if row.note}
							<Tooltip text={row.note}>
								<StickyNote class="size-4 text-muted-foreground inline-block" />
							</Tooltip>
						{:else if row.noteCount > 0}
							<Tooltip text={joinNoteTexts(row.noteTexts)} contentClass="whitespace-pre-line">
								<span class="inline-flex items-center gap-1 text-xs text-muted-foreground"><StickyNote class="size-3.5" />{row.noteCount}</span>
							</Tooltip>
						{:else}
							<span class="text-muted-foreground/40">–</span>
						{/if}
					</td>
					<td class="px-3 py-2 text-right text-muted-foreground whitespace-nowrap">
						{formatShortDate(row.addedAt)}
					</td>
				</tr>
			{/each}
		</tbody>
	</table>
</div>
