import { DownloadProgress } from '#lib/utils/downloadProgress.svelte.ts';

/**
 * Each download screen's one tracker, kept for the tab's life rather than per mount: a
 * download outlives its page, so a return finds its bar and Cancel, and each screen's one at
 * a time holds across pages. Per user, so the root layout's `clearPerUserStores` runs
 * `clearDownloads`: a download started before a sign-out never saves into the next session.
 */
export const backupDownload = new DownloadProgress();
export const exportDownload = new DownloadProgress();

export function clearDownloads(): void {
	backupDownload.reset();
	exportDownload.reset();
}
