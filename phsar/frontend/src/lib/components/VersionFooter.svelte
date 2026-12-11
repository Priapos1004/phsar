<script lang="ts">
  import { PUBLIC_APP_VERSION as version } from '$app/env/public';

  const hasReleaseTag = /^v\d/.test(version);
  const releaseUrl = `https://github.com/Priapos1004/phsar/releases/tag/${version}`;
</script>

<footer class="py-4 text-center text-xs text-muted-foreground">
  {#if hasReleaseTag}
    <a
      href={releaseUrl}
      target="_blank"
      rel="noopener noreferrer"
      class="hover:underline"
    >
      {version}
    </a>
  {:else}
    <span>{version}</span>
  {/if}
</footer>
