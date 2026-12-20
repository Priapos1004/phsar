<script lang="ts">
    import { onMount, getContext } from 'svelte';
    import { page } from '$app/state';
    import { api, ApiError } from '#lib/api.ts';
    import { Button } from '#lib/components/ui/button/index.ts';
    import * as Card from '#lib/components/ui/card/index.ts';
    import * as Select from '#lib/components/ui/select/index.ts';
    import { Label } from '#lib/components/ui/label/index.ts';
    import { Separator } from '#lib/components/ui/separator/index.ts';
    import Download from '@lucide/svelte/icons/download';
    import { userSettings } from '#lib/stores/userSettings.ts';
    import { get } from 'svelte/store';
    import DangerZone from '#lib/components/DangerZone.svelte';
    import ScrollRow from '#lib/components/ScrollRow.svelte';
    import InfoTip from '#lib/components/InfoTip.svelte';
    import RecommendationSettings from '#lib/components/RecommendationSettings.svelte';
    import DownloadProgressBar from '#lib/components/DownloadProgressBar.svelte';
    import { exportDownload as download } from '#lib/stores/downloads.ts';
    import TabNav, { activeTab } from '#lib/components/TabNav.svelte';
    import { dropPersonalRows } from '#lib/stores/browseRows.ts';
    import { pushToast } from '#lib/stores/toast.ts';
    import { THEMES, isValidTheme, themeArt } from '#lib/themes.ts';
    import * as cls from '#lib/styles/classes.ts';
    import type { ThemeKey } from '#lib/themes.ts';
    import type { UserSettings, UserSettingsUpdate } from '#lib/types/api.ts';

    const themeEntries = Object.entries(THEMES) as [ThemeKey, typeof THEMES[ThemeKey]][];

    // General holds the app's look and the account; a tab of its own keeps the settings that
    // tune what the app suggests together as they grow.
    const TABS: { key: 'general' | 'recommendations'; label: string }[] = [
        { key: 'general', label: 'General' },
        { key: 'recommendations', label: 'Recommendations' },
    ];
    let active = $derived(activeTab(page.url, TABS, 'general'));

    const getUserRole = getContext<() => string | null>('userRole');

    // Read from the shared store so changes propagate immediately across the app
    let settings = $derived($userSettings);
    let error = $state('');

    onMount(async () => {
        // If store is empty (e.g. direct navigation), fetch from API
        if (!get(userSettings)) {
            try {
                userSettings.set(await api.get<UserSettings>('/users/settings'));
            } catch (err) {
                if (err instanceof ApiError) error = err.detail;
                else error = 'Failed to load settings.';
            }
        }
    });

    // A setting can change what a cached personal row shows (the recommender reads its own,
    // and names a reason in the name language), so those rows reload.
    async function saveSetting(update: UserSettingsUpdate) {
        if (!settings) return;
        try {
            const updated = await api.put<UserSettings>('/users/settings', update);
            userSettings.set(updated);
            dropPersonalRows();
            pushToast('Settings updated');
        } catch (err) {
            if (err instanceof ApiError) error = err.detail;
            else error = 'Failed to save settings.';
        }
    }

    const exportAs = (format: 'json' | 'csv') =>
        download.start(`${format.toUpperCase()} export`, '/users/export', { format });

    let role = $derived(getUserRole());
    let isRestricted = $derived(role === 'restricted_user');

    const prefRow = `flex items-center justify-between gap-4 ${cls.stackOnPhone}`;

    function isSelectedTheme(storedKey: string, themeKey: string): boolean {
        if (isValidTheme(storedKey)) return storedKey === themeKey;
        return themeKey === 'default';
    }
</script>

<svelte:head>
	<title>Settings — Phsar</title>
</svelte:head>

<div class="{cls.panelWidth} space-y-6">
    <h1 class="text-2xl font-bold text-white">Settings</h1>

    {#if error}
        <p class="text-destructive text-sm">{error}</p>
    {/if}

    <TabNav tabs={TABS} {active} basePath="/settings" ariaLabel="Settings sections" />

    {#if settings && active === 'recommendations'}
        <RecommendationSettings {settings} {isRestricted} onSave={saveSetting} />
    {:else if settings}
        <!-- Theme -->
        <Card.Root>
            <Card.Header>
                <h2 class="text-lg font-semibold text-card-foreground">Theme</h2>
                <p class="text-sm text-muted-foreground">Design your lobby</p>
            </Card.Header>
            <Card.Content>
                <ScrollRow class="gap-4">
                    {#each themeEntries as [key, theme]}
                        <button
                            class="flex-shrink-0 snap-start rounded-lg overflow-hidden border-2 transition w-48 sm:w-56 {isSelectedTheme(settings.theme, key) ? 'border-primary ring-2 ring-primary/50' : 'border-transparent hover:border-muted-foreground/30'}"
                            onclick={() => saveSetting({ theme: key })}
                        >
                            <img
                                src={themeArt(key).thumb}
                                alt={theme.label}
                                class="w-full aspect-video object-cover"
                            />
                            <span class="block text-center text-sm text-card-foreground py-1.5 font-medium">{theme.label}</span>
                        </button>
                    {/each}
                </ScrollRow>
            </Card.Content>
        </Card.Root>

        <!-- Preferences -->
        <Card.Root>
            <Card.Header>
                <h2 class="text-lg font-semibold text-card-foreground">Preferences</h2>
            </Card.Header>
            <Card.Content class="space-y-5">
                <!-- Name Language -->
                <div class={prefRow}>
                    <Label>Name Language</Label>
                    <Select.Root
                        type="single"
                        value={settings.name_language}
                        onValueChange={(v) => { if (v) saveSetting({ name_language: v as UserSettings['name_language'] }); }}
                    >
                        <Select.Trigger class="w-40 shrink-0">
                            {settings.name_language.charAt(0).toUpperCase() + settings.name_language.slice(1)}
                        </Select.Trigger>
                        <Select.Content>
                            <Select.Item value="english">English</Select.Item>
                            <Select.Item value="japanese">Japanese</Select.Item>
                            <Select.Item value="romaji">Romaji</Select.Item>
                        </Select.Content>
                    </Select.Root>
                </div>

                <Separator />

                <!-- Default Search View -->
                <div class={prefRow}>
                    <div class="flex items-center gap-1.5">
                        <Label>Default Search View</Label>
                        <InfoTip
                            label="What the default search view does"
                            text="Which results a search from the Home page shows by default."
                            terms={[
                                { label: 'Anime', title: 'One result per anime, its seasons, movies and specials together' },
                                { label: 'Media', title: 'Each season, movie and special as a result of its own' },
                            ]}
                        />
                    </div>
                    <Select.Root
                        type="single"
                        value={settings.default_search_view}
                        onValueChange={(v) => { if (v) saveSetting({ default_search_view: v as UserSettings['default_search_view'] }); }}
                    >
                        <Select.Trigger class="w-40 shrink-0">
                            {settings.default_search_view.charAt(0).toUpperCase() + settings.default_search_view.slice(1)}
                        </Select.Trigger>
                        <Select.Content>
                            <Select.Item value="anime">Anime</Select.Item>
                            <Select.Item value="media">Media</Select.Item>
                        </Select.Content>
                    </Select.Root>
                </div>

                <Separator />

                <!-- Rating Step — disabled for guests (they can't rate) -->
                <div class={prefRow}>
                    <div>
                        <Label>Rating Step</Label>
                        <p class="text-xs text-muted-foreground mt-0.5">
                            {#if isRestricted}
                                Off for guest accounts
                            {/if}
                        </p>
                    </div>
                    <Select.Root
                        type="single"
                        value={settings.rating_step}
                        disabled={isRestricted}
                        onValueChange={(v) => { if (v) saveSetting({ rating_step: v as UserSettings['rating_step'] }); }}
                    >
                        <Select.Trigger class="w-40 shrink-0">
                            {settings.rating_step}
                        </Select.Trigger>
                        <Select.Content>
                            <Select.Item value="0.5">0.5</Select.Item>
                            <Select.Item value="0.25">0.25</Select.Item>
                            <Select.Item value="0.1">0.1</Select.Item>
                            <Select.Item value="0.01">0.01</Select.Item>
                        </Select.Content>
                    </Select.Root>
                </div>

                <Separator />

                <!-- Spoiler Level — pinned off + disabled for guests: they
                     can't rate, so a frontier would freeze at episode 1 of
                     every anime and "hide" would blank the catalogue. -->
                <div class={prefRow}>
                    <div>
                        <div class="flex items-center gap-1.5">
                            <Label>Spoiler Protection</Label>
                            <InfoTip
                                label="What counts as a spoiler"
                                text="An anime's media are its seasons, movies and specials. Every media up to the next main-story one you haven't rated stays visible; those after it are spoilers, and rating it reveals the next. Media you rated always show, and the anime's own cover and description are never hidden."
                            />
                        </div>
                        <p class="text-xs text-muted-foreground mt-0.5">
                            {#if isRestricted}
                                Off for guest accounts
                            {:else if settings.spoiler_level === 'off'}
                                No spoiler protection
                            {:else if settings.spoiler_level === 'blur'}
                                Blur covers and descriptions to avoid spoilers
                            {:else}
                                Blur covers and descriptions, and hide spoiler media from search results
                            {/if}
                        </p>
                    </div>
                    <Select.Root
                        type="single"
                        value={isRestricted ? 'off' : settings.spoiler_level}
                        disabled={isRestricted}
                        onValueChange={(v) => { if (v) saveSetting({ spoiler_level: v as UserSettings['spoiler_level'] }); }}
                    >
                        <Select.Trigger class="w-40 shrink-0">
                            {@const level = isRestricted ? 'off' : settings.spoiler_level}
                            {level === 'off' ? 'Off' : level === 'blur' ? 'Blur' : 'Hide'}
                        </Select.Trigger>
                        <Select.Content>
                            <Select.Item value="off">Off</Select.Item>
                            <Select.Item value="blur">Blur</Select.Item>
                            <Select.Item value="hide">Hide</Select.Item>
                        </Select.Content>
                    </Select.Root>
                </div>
            </Card.Content>
        </Card.Root>

        <!-- Data Export — disabled for guests (no ratings/watchlist to export) -->
        <Card.Root>
            <Card.Header>
                <h2 class="text-lg font-semibold text-card-foreground">Data Export</h2>
                <p class="text-sm text-muted-foreground">
                    {isRestricted
                        ? 'Guest accounts have no ratings or watchlist to export'
                        : 'Download your ratings and watchlist'}
                </p>
            </Card.Header>
            <Card.Content class="space-y-4">
                <div class="flex gap-3">
                    <Button variant="secondary" disabled={isRestricted || download.active} onclick={() => exportAs('json')}>
                        <Download class="w-4 h-4 mr-2" />
                        JSON
                    </Button>
                    <Button variant="secondary" disabled={isRestricted || download.active} onclick={() => exportAs('csv')}>
                        <Download class="w-4 h-4 mr-2" />
                        CSV
                    </Button>
                </div>
                <DownloadProgressBar {download} waitingText="Preparing your export…" />
            </Card.Content>
        </Card.Root>

        <!-- Danger Zone -->
        <DangerZone {isRestricted} />

    {:else if !error}
        <p class="text-muted-foreground">Loading settings...</p>
    {/if}
</div>
