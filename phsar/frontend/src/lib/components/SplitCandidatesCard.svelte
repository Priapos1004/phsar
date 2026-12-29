<script lang="ts">
    import { Button } from '#lib/components/ui/button/index.ts';
    import * as Card from '#lib/components/ui/card/index.ts';
    import { Badge } from '#lib/components/ui/badge/index.ts';
    import Tooltip from '#lib/components/Tooltip.svelte';
    import DismissedDecisionsSection from '#lib/components/admin/DismissedDecisionsSection.svelte';
    import ExpandToggle from '#lib/components/admin/ExpandToggle.svelte';
    import Split from '@lucide/svelte/icons/split';
    import X from '@lucide/svelte/icons/x';
    import RefreshCw from '@lucide/svelte/icons/refresh-cw';
    import Search from '@lucide/svelte/icons/search';
    import { buildDetailHref } from '#lib/utils/navigation.ts';
    import { formatRelationType, resolveTitle } from '#lib/utils/formatString.ts';
    import { userSettings } from '#lib/stores/userSettings.ts';
    import { confirmClick } from '#lib/utils/arm.svelte.ts';
    import { CurationQueue } from '#lib/utils/curationQueue.svelte.ts';
    import type { SplitCandidateListItem, SplitResult } from '#lib/types/api.ts';

    let nameLanguage = $derived($userSettings?.name_language ?? 'english');

    const queue = new CurationQueue<SplitCandidateListItem>('split');
    let confirmSplitUuid = $state<string | null>(null);
    let confirmDismissUuid = $state<string | null>(null);
    let expandedClusters = $state<Record<string, boolean>>({});

    async function handleSplit(uuid: string) {
        const result = await queue.decide<SplitResult>(uuid, 'split');
        if (!result) return;
        const count = result.new_anime_uuids.length;
        queue.info = `Split succeeded — ${count} new anime row${count === 1 ? '' : 's'} created.`;
    }

    function sourceSummaryLine(c: SplitCandidateListItem): string {
        const a = c.source_anime;
        const parts: string[] = [];
        if (a.earliest_year !== null) parts.push(String(a.earliest_year));
        parts.push(`${a.media_count} media`);
        if (a.rating_count > 0) parts.push(`${a.rating_count} rating${a.rating_count === 1 ? '' : 's'}`);
        if (a.studios.length > 0) parts.push(a.studios.slice(0, 2).join(', '));
        return parts.join(' · ');
    }
</script>

<Card.Root>
    <Card.Header>
        <div class="flex items-center justify-between">
            <h2 class="text-lg font-semibold text-card-foreground">Split Candidates ({queue.rows.length})</h2>
            <div class="flex items-center gap-1">
                <Tooltip text="Re-run disjoint-franchise detection across the catalog">
                    {#snippet trigger(props)}
                        <Button
                            {...props}
                            variant="ghost"
                            size="sm"
                            onclick={() => queue.redetect()}
                            disabled={queue.busy}
                            aria-label="Re-run disjoint-franchise detection"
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
            Anime that bundle disjoint sub-franchises (e.g. BNHA + Vigilante under one row). Splitting creates a fresh anime per cluster and re-parents the media — ratings stay attached to the same media.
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
            <p class="text-muted-foreground text-sm">No pending split candidates.</p>
        {:else}
            <div class="space-y-3">
                {#each queue.rows as c (c.uuid)}
                    {@const sourceTitle = resolveTitle(c.source_anime.title, c.source_anime.name_eng, c.source_anime.name_jap, nameLanguage)}
                    <div class="rounded-lg border bg-muted/30 px-4 py-3 space-y-3">
                        <div class="flex items-center gap-2 flex-wrap text-xs">
                            <Badge class="bg-primary/10 text-primary">
                                {c.clusters.length} cluster{c.clusters.length === 1 ? '' : 's'}
                            </Badge>
                            <span class="text-muted-foreground">{c.detected_by}</span>
                        </div>

                        <div class="rounded border bg-card px-3 py-2 space-y-1">
                            <div class="text-xs font-semibold uppercase text-muted-foreground tracking-wide">
                                Source anime (will lose extracted clusters)
                            </div>
                            <!-- Same-tab with a `curation` origin, as in MergeCandidatesCard. -->
                            <a
                                href={buildDetailHref('anime', c.source_anime.uuid, { from: 'curation' })}
                                class="text-sm font-medium text-card-foreground hover:text-primary transition block"
                            >
                                {sourceTitle}
                            </a>
                            {#if c.source_anime.name_eng && c.source_anime.name_eng !== sourceTitle}
                                <p class="text-xs text-muted-foreground">{c.source_anime.name_eng}</p>
                            {/if}
                            <p class="text-xs text-muted-foreground">{sourceSummaryLine(c)}</p>
                        </div>

                        <div class="text-xs">
                            <ExpandToggle
                                open={expandedClusters[c.uuid]}
                                label={`${c.clusters.reduce((acc, cl) => acc + cl.members.length, 0)} media across ${c.clusters.length} new anime row${c.clusters.length === 1 ? '' : 's'}`}
                                onclick={() => (expandedClusters[c.uuid] = !expandedClusters[c.uuid])}
                            />
                            {#if expandedClusters[c.uuid]}
                                <div class="mt-2 space-y-3">
                                    {#each c.clusters as cluster, ci (cluster.suggested_anchor_mal_id)}
                                        <div class="ml-4 rounded border bg-card/50 p-2">
                                            <div class="text-xs font-semibold text-card-foreground mb-1">
                                                Cluster #{ci + 1} — anchor mal_id={cluster.suggested_anchor_mal_id}
                                            </div>
                                            <ul class="space-y-0.5 text-muted-foreground">
                                                {#each cluster.members as m (m.media_uuid)}
                                                    <li class="flex items-baseline gap-2">
                                                        <span class="text-card-foreground">{resolveTitle(m.title, m.name_eng, m.name_jap, nameLanguage)}</span>
                                                        <span class="text-xs">
                                                            {m.media_type} · {formatRelationType(m.relation_type)}
                                                        </span>
                                                    </li>
                                                {/each}
                                            </ul>
                                            {#if cluster.bridge_edges.length > 0}
                                                <div class="text-xs mt-2 text-muted-foreground">
                                                    Bridge edge{cluster.bridge_edges.length === 1 ? '' : 's'}:
                                                    {cluster.bridge_edges.map((e) => e[2]).join(', ')}
                                                </div>
                                            {:else}
                                                <div class="text-xs mt-2 text-muted-foreground italic">
                                                    No bridge edges — orphan via dropped/dangling MAL relations.
                                                </div>
                                            {/if}
                                        </div>
                                    {/each}
                                </div>
                            {/if}
                        </div>

                        <div class="flex justify-end gap-2 pt-1">
                            {#if confirmSplitUuid === c.uuid}
                                <Button variant="secondary" size="sm" onclick={() => (confirmSplitUuid = null)} disabled={queue.busyUuid === c.uuid}>
                                    Cancel
                                </Button>
                                <Button size="sm" onclick={confirmClick(() => void handleSplit(c.uuid))} disabled={queue.busyUuid === c.uuid}>
                                    {queue.busyUuid === c.uuid ? 'Splitting…' : 'Confirm split'}
                                </Button>
                            {:else if confirmDismissUuid === c.uuid}
                                <Button variant="secondary" size="sm" onclick={() => (confirmDismissUuid = null)} disabled={queue.busyUuid === c.uuid}>
                                    Cancel
                                </Button>
                                <Button variant="destructive" size="sm" onclick={confirmClick(() => void queue.decide(c.uuid, 'dismiss'))} disabled={queue.busyUuid === c.uuid}>
                                    {queue.busyUuid === c.uuid ? 'Dismissing…' : 'Confirm dismiss'}
                                </Button>
                            {:else}
                                <Tooltip text="Dismiss — keep bundled">
                                    {#snippet trigger(props)}
                                        <Button {...props} variant="ghost" size="sm" onclick={() => (confirmDismissUuid = c.uuid)}>
                                            <X class="size-4 mr-1" /> Dismiss
                                        </Button>
                                    {/snippet}
                                </Tooltip>
                                <Tooltip text="Split clusters into separate anime">
                                    {#snippet trigger(props)}
                                        <Button {...props} size="sm" onclick={() => (confirmSplitUuid = c.uuid)}>
                                            <Split class="size-4 mr-1" /> Split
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
            kind="split"
            basePath={queue.path}
            onResurfaced={() => queue.redetect()}
        >
            {#snippet row(item: SplitCandidateListItem)}
                <div class="text-sm font-medium text-card-foreground">{resolveTitle(item.source_anime.title, item.source_anime.name_eng, item.source_anime.name_jap, nameLanguage)}</div>
                {#each item.clusters as cluster, i (i)}
                    <p class="text-[11px] text-muted-foreground">
                        <span class="text-card-foreground/70">would split off:</span>
                        {cluster.members.map((m) => resolveTitle(m.title, m.name_eng, m.name_jap, nameLanguage)).join(', ') || '—'}
                    </p>
                {/each}
                <p class="text-[11px] text-muted-foreground/70">{item.detected_by}</p>
            {/snippet}
        </DismissedDecisionsSection>
    </Card.Content>
</Card.Root>
