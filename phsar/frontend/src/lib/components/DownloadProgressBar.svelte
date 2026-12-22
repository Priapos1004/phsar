<script lang="ts">
	// What a `DownloadProgress` is doing. Indeterminate while the server prepares the file, and
	// while a body arrives with no usable total (a compressed one, api.ts's `downloadBlob` says
	// why).
	import { Button } from '#lib/components/ui/button/index.ts';
	import { Progress } from '#lib/components/ui/progress/index.ts';
	import { formatBytes, percentOf } from '#lib/utils/formatString.ts';
	import type { DownloadProgress } from '#lib/utils/downloadProgress.svelte.ts';

	let {
		download,
		waitingText = 'Waiting for the server…',
	}: { download: DownloadProgress; waitingText?: string } = $props();

	let failed = $derived(download.phase === 'failed');
	let sized = $derived(download.total !== null);

	let status = $derived.by(() => {
		const { phase, received, total, error } = download;
		const sofar = total !== null ? `${formatBytes(received)} of ${formatBytes(total)}` : formatBytes(received);
		if (phase === 'waiting') return waitingText;
		// Short enough for one line on a phone.
		if (phase === 'failed') {
			if (error) return error;
			if (received === 0) return 'Connection lost';
			return `Connection lost ${total !== null ? 'at' : 'after'} ${sofar}`;
		}
		if (total === null) return `${sofar} so far`;
		// Floored, so 100% only once the file is whole.
		return `${Math.floor(percentOf(received, total))}% · ${sofar}`;
	});
</script>

{#if download.phase !== 'idle'}
	<!-- The frame the admin cards' rows use, so it reads as one item rather than loose lines. -->
	<div class="space-y-1.5 rounded-lg border px-4 py-3 bg-muted/30 {failed ? 'border-destructive/40' : ''}">
		<div class="flex items-center justify-between gap-2">
			<span class="min-w-0 truncate text-sm font-medium text-card-foreground" title={download.label}>
				{download.label}
			</span>
			<Button
				variant="ghost"
				size="sm"
				onclick={() => (failed ? download.dismiss() : download.cancel())}
			>
				{failed ? 'Dismiss' : 'Cancel'}
			</Button>
		</div>
		<Progress
			value={sized ? download.received : null}
			max={download.total ?? 100}
			aria-label={download.label}
			class={failed ? 'bg-destructive/20 *:bg-destructive' : sized ? '' : 'animate-pulse'}
		/>
		<p class="text-xs {failed ? 'text-destructive' : 'text-muted-foreground'}" role={failed ? 'alert' : undefined}>
			{status}
		</p>
	</div>
{/if}
