<script lang="ts">
	import SearchBar from '#lib/components/SearchBar.svelte';
	import BrowsePageRows from '#lib/components/BrowsePageRows.svelte';
	import { navigateToSearch } from '#lib/utils/navigation.ts';
	import { defaultSearchView } from '#lib/stores/userSettings.ts';
	import type { MediaSearchFilters } from '#lib/utils/search.ts';
	import * as cls from '#lib/styles/classes.ts';
    import InfoDiashow from '#lib/components/InfoDiashow.svelte';

	let defaultView = $derived($defaultSearchView);

	function handleSearch(data: MediaSearchFilters) {
		navigateToSearch({ ...data, view_type: defaultView });
	}
</script>

<svelte:head>
	<title>Home — Phsar</title>
</svelte:head>

<div class={`${cls.container} pb-10 ${cls.sectionSpacing}`}>
	<!-- Top section: InfoDiashow -->
	<InfoDiashow />

	<!-- Search bar -->
	<SearchBar viewType={defaultView} onSearch={handleSearch} />

	<!-- Sections below -->
	<div class={cls.sectionSpacing}>
        <BrowsePageRows page="home" />
    </div>
</div>
