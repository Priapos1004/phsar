<script lang="ts">
    import { Button } from '#lib/components/ui/button/index.ts';
    import * as Card from '#lib/components/ui/card/index.ts';
    import { Badge } from '#lib/components/ui/badge/index.ts';
    import Tooltip from '#lib/components/Tooltip.svelte';
    import DismissedDecisionsSection from '#lib/components/admin/DismissedDecisionsSection.svelte';
    import ExpandToggle from '#lib/components/admin/ExpandToggle.svelte';
    import GitMerge from '@lucide/svelte/icons/git-merge';
    import Split from '@lucide/svelte/icons/split';
    import X from '@lucide/svelte/icons/x';
    import RefreshCw from '@lucide/svelte/icons/refresh-cw';
    import ArrowLeftRight from '@lucide/svelte/icons/arrow-left-right';
    import Search from '@lucide/svelte/icons/search';
    import { buildDetailHref } from '#lib/utils/navigation.ts';
    import { formatRelationType, resolveTitle } from '#lib/utils/formatString.ts';
    import { userSettings } from '#lib/stores/userSettings.ts';
    import { confirmClick } from '#lib/utils/arm.svelte.ts';
    import { CurationQueue } from '#lib/utils/curationQueue.svelte.ts';
    import type {
        FollowingSplit,
        FollowingSplitMember,
        MergeCandidateAnimeSummary,
        MergeCandidateListItem,
    } from '#lib/types/api.ts';

    let nameLanguage = $derived($userSettings?.name_language ?? 'english');

    const queue = new CurationQueue<MergeCandidateListItem>('merge');
    let confirmMergeUuid = $state<string | null>(null);
    let confirmDismissUuid = $state<string | null>(null);
    // The side Swap picked to keep, by candidate: the backend's order is just a recommendation. By
    // uuid, because a reload can bring the pair back in the other order.
    let picked = $state<Record<string, string>>({});
    let previewExpanded = $state<Record<string, boolean>>({});
    let splitExpanded = $state<Record<string, boolean>>({});

    function sides(c: MergeCandidateListItem): [MergeCandidateAnimeSummary, MergeCandidateAnimeSummary] {
        return picked[c.uuid] === c.anime_b.uuid ? [c.anime_b, c.anime_a] : [c.anime_a, c.anime_b];
    }

    function keptUuid(c: MergeCandidateListItem): string {
        return sides(c)[0].uuid;
    }

    /** The split this merge would raise with the kept side as it stands, so Swap can change it. */
    function followingSplit(c: MergeCandidateListItem): FollowingSplit | null {
        const split = c.following_split;
        return split?.raised_if_kept.includes(keptUuid(c)) ? split : null;
    }

    function summaryLine(a: MergeCandidateAnimeSummary): string {
        const parts: string[] = [];
        if (a.earliest_year !== null) parts.push(String(a.earliest_year));
        parts.push(`${a.media_count} media`);
        if (a.rating_count > 0) parts.push(`${a.rating_count} rating${a.rating_count === 1 ? '' : 's'}`);
        return parts.join(' · ');
    }

    /** The two studios a side shows. The ones both anime credit come first: a shared
     *  studio is what gates the title detectors, so it is the evidence the admin is
     *  checking. The rest keep the server's most-frequent-first order. */
    function shownStudios(own: string[], other: string[]): { name: string; shared: boolean }[] {
        const otherSet = new Set(other);
        // A stable sort, so each group keeps the server's order.
        return own.map((name) => ({ name, shared: otherSet.has(name) }))
            .sort((a, b) => Number(b.shared) - Number(a.shared))
            .slice(0, 2);
    }
</script>

<!-- A title with its note right-aligned: in a `w-fit` list the notes form one column beside the longest title. -->
{#snippet mediaRow(media: Pick<FollowingSplitMember, 'title' | 'name_eng' | 'name_jap'>, note: string)}
    <li class="flex items-baseline justify-between gap-2">
        <span class="text-card-foreground">{resolveTitle(media.title, media.name_eng, media.name_jap, nameLanguage)}</span>
        <span class="text-right">{note}</span>
    </li>
{/snippet}

<Card.Root>
    <Card.Header>
        <div class="flex items-center justify-between">
            <h2 class="text-lg font-semibold text-card-foreground">Merge Candidates ({queue.rows.length})</h2>
            <div class="flex items-center gap-1">
                <Tooltip text="Re-run detection across the existing catalog (useful after restoring a backup)">
                    {#snippet trigger(props)}
                        <Button
                            {...props}
                            variant="ghost"
                            size="sm"
                            onclick={() => queue.redetect()}
                            disabled={queue.busy}
                            aria-label="Re-run duplicate detection"
                        >
                            <Search class="size-4 {queue.redetecting ? 'animate-pulse' : ''}" />
                        </Button>
                    {/snippet}
                </Tooltip>
                <Tooltip text="Refresh">
                    {#snippet trigger(props)}
                        <Button {...props} variant="ghost" size="sm" onclick={() => queue.load()} disabled={queue.busy} aria-label="Refresh">
                            <RefreshCw class="size-4 {queue.refreshing ? 'animate-spin' : ''}" />
                        </Button>
                    {/snippet}
                </Tooltip>
            </div>
        </div>
        <p class="text-xs text-muted-foreground">
            Pairs flagged by the duplicate detector. Merging re-parents B's media onto A and deletes B.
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
            <p class="text-muted-foreground text-sm">No pending merge candidates.</p>
        {:else}
            <div class="space-y-3">
                {#each queue.rows as c (c.uuid)}
                    {@const split = followingSplit(c)}
                    <div class="rounded-lg border bg-muted/30 px-4 py-3 space-y-3">
                        <div class="flex items-center gap-2 flex-wrap text-xs">
                            <Badge class="bg-primary/10 text-primary">
                                {(c.similarity_score * 100).toFixed(0)}% match
                            </Badge>
                            {#if split}
                                <Badge><Split /> Split follows</Badge>
                            {/if}
                            <span class="text-muted-foreground">{c.detected_by}</span>
                            <Tooltip text="Swap A/B">
                                {#snippet trigger(props)}
                                    <Button
                                        {...props}
                                        variant="ghost"
                                        size="sm"
                                        class="h-6 px-2 text-xs ml-auto"
                                        onclick={() => (picked[c.uuid] = sides(c)[1].uuid)}
                                    >
                                        <ArrowLeftRight class="size-3 mr-1" /> Swap
                                    </Button>
                                {/snippet}
                            </Tooltip>
                        </div>

                        <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
                            {#each sides(c) as anime, i (anime.uuid)}
                                {@const animeTitle = resolveTitle(anime.title, anime.name_eng, anime.name_jap, nameLanguage)}
                                {@const studios = shownStudios(anime.studios, sides(c)[1 - i].studios)}
                                <div class="rounded border bg-card px-3 py-2 space-y-1">
                                    <div class="text-xs font-semibold uppercase text-muted-foreground tracking-wide">
                                        Anime {i === 0 ? 'A (kept)' : 'B (merged in)'}
                                    </div>
                                    <!-- Same tab, carrying a `curation` origin, so verifying a pair
                                         returns to this list via "Back to curation" — the list is
                                         short, so there is no scroll position to lose. The
                                         job-detail change cards open a new tab instead and argue
                                         that at their own link. -->
                                    <a
                                        href={buildDetailHref('anime', anime.uuid, { from: 'curation' })}
                                        class="text-sm font-medium text-card-foreground hover:text-primary transition block"
                                    >
                                        {animeTitle}
                                    </a>
                                    {#if anime.name_eng && anime.name_eng !== animeTitle}
                                        <p class="text-xs text-muted-foreground">{anime.name_eng}</p>
                                    {/if}
                                    <p class="text-xs text-muted-foreground">
                                        {summaryLine(anime)}{#each studios as s, j (s.name)}{j ? ', ' : ' · '}<span class={s.shared ? 'font-medium text-primary' : undefined}>{s.name}</span>{/each}
                                    </p>
                                </div>
                            {/each}
                        </div>

                        {#if c.pending_reclassifications.length > 0}
                            <div class="text-xs">
                                <ExpandToggle
                                    open={previewExpanded[c.uuid]}
                                    label={`${c.pending_reclassifications.length} media will be reclassified`}
                                    onclick={() => (previewExpanded[c.uuid] = !previewExpanded[c.uuid])}
                                />
                                {#if previewExpanded[c.uuid]}
                                    <ul class="mt-2 ml-4 w-fit space-y-1 text-muted-foreground">
                                        {#each c.pending_reclassifications as p (p.media_uuid)}
                                            {@render mediaRow(p, `${formatRelationType(p.old_relation_type)} → ${formatRelationType(p.new_relation_type)}`)}
                                        {/each}
                                    </ul>
                                {/if}
                            </div>
                        {/if}

                        {#if split}
                            <div class="text-xs">
                                <ExpandToggle
                                    open={splitExpanded[c.uuid]}
                                    label={`A split will appear for ${split.clusters.flat().length} of ${c.anime_a.media_count + c.anime_b.media_count} media`}
                                    onclick={() => (splitExpanded[c.uuid] = !splitExpanded[c.uuid])}
                                />
                                {#if splitExpanded[c.uuid]}
                                    <div class="mt-2 ml-4 w-fit space-y-2 text-muted-foreground">
                                        {#each split.clusters as cluster, i (cluster[0].media_uuid)}
                                            <div>
                                                {#if split.clusters.length > 1}
                                                    <p class="mb-1 font-semibold">New anime {i + 1}</p>
                                                {/if}
                                                <ul class="space-y-1">
                                                    {#each cluster as m (m.media_uuid)}
                                                        {@render mediaRow(m, m.anime_uuid === keptUuid(c) ? 'A' : 'B')}
                                                    {/each}
                                                </ul>
                                            </div>
                                        {/each}
                                    </div>
                                {/if}
                            </div>
                        {/if}

                        <div class="flex justify-end gap-2 pt-1">
                            {#if confirmMergeUuid === c.uuid}
                                <Button variant="secondary" size="sm" onclick={() => (confirmMergeUuid = null)} disabled={queue.busyUuid === c.uuid}>
                                    Cancel
                                </Button>
                                <Button size="sm" onclick={confirmClick(() => void queue.decide(c.uuid, 'merge', { keep_uuid: keptUuid(c) }))} disabled={queue.busyUuid === c.uuid}>
                                    {queue.busyUuid === c.uuid ? 'Merging…' : 'Confirm merge'}
                                </Button>
                            {:else if confirmDismissUuid === c.uuid}
                                <Button variant="secondary" size="sm" onclick={() => (confirmDismissUuid = null)} disabled={queue.busyUuid === c.uuid}>
                                    Cancel
                                </Button>
                                <Button variant="destructive" size="sm" onclick={confirmClick(() => void queue.decide(c.uuid, 'dismiss'))} disabled={queue.busyUuid === c.uuid}>
                                    {queue.busyUuid === c.uuid ? 'Dismissing…' : 'Confirm dismiss'}
                                </Button>
                            {:else}
                                <Tooltip text="Dismiss — not a duplicate">
                                    {#snippet trigger(props)}
                                        <Button {...props} variant="ghost" size="sm" onclick={() => (confirmDismissUuid = c.uuid)}>
                                            <X class="size-4 mr-1" /> Dismiss
                                        </Button>
                                    {/snippet}
                                </Tooltip>
                                <Tooltip text="Merge B into A">
                                    {#snippet trigger(props)}
                                        <Button {...props} size="sm" onclick={() => (confirmMergeUuid = c.uuid)}>
                                            <GitMerge class="size-4 mr-1" /> Merge
                                        </Button>
                                    {/snippet}
                                </Tooltip>
                            {/if}
                        </div>
                    </div>
                {/each}
            </div>
        {/if}

        <DismissedDecisionsSection
            kind="merge"
            basePath={queue.path}
            onResurfaced={() => queue.redetect()}
        >
            {#snippet row(item: MergeCandidateListItem)}
                <div class="text-sm text-card-foreground flex items-center gap-1.5 flex-wrap">
                    <span class="font-medium">{resolveTitle(item.anime_a.title, item.anime_a.name_eng, item.anime_a.name_jap, nameLanguage)}</span>
                    <ArrowLeftRight class="size-3 text-muted-foreground shrink-0" />
                    <span class="font-medium">{resolveTitle(item.anime_b.title, item.anime_b.name_eng, item.anime_b.name_jap, nameLanguage)}</span>
                </div>
                <p class="text-[11px] text-muted-foreground">
                    {item.detected_by} · {(item.similarity_score * 100).toFixed(0)}% match
                </p>
            {/snippet}
        </DismissedDecisionsSection>
    </Card.Content>
</Card.Root>
