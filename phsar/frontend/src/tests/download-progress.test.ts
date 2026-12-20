import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/svelte';
import { tick } from 'svelte';
import { api, ApiError } from '#lib/api.ts';
import DownloadProgressBar from '#lib/components/DownloadProgressBar.svelte';
import { DownloadProgress } from '#lib/utils/downloadProgress.svelte.ts';
import { backupDownload, clearDownloads, exportDownload } from '#lib/stores/downloads.ts';

vi.mock('#lib/api.ts', async (importOriginal) => {
	const actual = await importOriginal<typeof import('#lib/api.ts')>();
	return { ...actual, api: { ...actual.api, downloadBlob: vi.fn() } };
});

const MB = 1024 * 1024;

type DownloadOptions = Parameters<typeof api.downloadBlob>[1];

/** Starts a download the test drives: its progress through the captured options, its end through
 *  `resolve` or `reject`. A cancel rejects it with the signal's reason, as the real one does. */
async function startDownload() {
	let options!: DownloadOptions;
	let resolve!: () => void;
	let reject!: (err: unknown) => void;
	vi.mocked(api.downloadBlob).mockImplementation(
		(_path, opts) =>
			new Promise<void>((res, rej) => {
				options = opts;
				resolve = res;
				reject = rej;
				opts?.signal?.addEventListener('abort', () => rej(opts.signal?.reason));
			}),
	);
	const download = new DownloadProgress();
	render(DownloadProgressBar, { download });
	const done = download.start('backup.dump', '/admin/backups/download', { filename: 'backup.dump' });
	await tick();
	// The mock ran inside `start`, so they are all set by now.
	return {
		download,
		done,
		resolve,
		reject,
		signal: options?.signal,
		progress: async (received: number, total: number | null) => {
			options?.onProgress?.(received, total);
			await tick();
		},
	};
}

describe('DownloadProgressBar', () => {
	beforeEach(() => {
		vi.mocked(api.downloadBlob).mockReset();
	});

	it('waits for the server, then shows the percent and the sizes, and goes once saved', async () => {
		const d = await startDownload();
		expect(screen.getByText('backup.dump')).toBeInTheDocument();
		expect(screen.getByText('Waiting for the server…')).toBeInTheDocument();

		await d.progress(44 * MB, 88 * MB);
		expect(screen.getByText('50% · 44.0 MB of 88.0 MB')).toBeInTheDocument();

		d.resolve();
		await d.done;
		await tick();
		expect(screen.queryByText('backup.dump')).toBeNull();
	});

	it('starts nothing more while one runs', async () => {
		const d = await startDownload();
		await d.download.start('other.dump', '/admin/backups/download', { filename: 'other.dump' });
		expect(api.downloadBlob).toHaveBeenCalledOnce();
		expect(screen.getByText('backup.dump')).toBeInTheDocument();
		d.resolve();
		await d.done;
	});

	it('counts the bytes so far when the total is unknown', async () => {
		const d = await startDownload();
		await d.progress(1.2 * MB, null);
		expect(screen.getByText('1.2 MB so far')).toBeInTheDocument();
	});

	it('cancels the download and goes quietly', async () => {
		const d = await startDownload();
		await d.progress(4 * MB, 88 * MB);

		await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
		expect(d.signal?.aborted).toBe(true);
		await d.done;
		await tick();
		expect(screen.queryByText('backup.dump')).toBeNull();
		expect(screen.queryByRole('alert')).toBeNull();
	});

	it('keeps a failure in view with how far it got, until dismissed', async () => {
		const d = await startDownload();
		await d.progress(44 * MB, 88 * MB);

		d.reject(new TypeError('network error'));
		await d.done;
		await tick();
		expect(screen.getByRole('alert')).toHaveTextContent('Connection lost at 44.0 MB of 88.0 MB');

		await fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
		expect(screen.queryByText('backup.dump')).toBeNull();
	});

	it("names the server's reason for a failure before the headers", async () => {
		const d = await startDownload();

		d.reject(new ApiError(404, 'Backup not found'));
		await d.done;
		await tick();
		expect(screen.getByRole('alert')).toHaveTextContent('Backup not found');
	});
});

describe('clearDownloads', () => {
	it('cancels a running download and clears a failure, so nothing reaches the next user', async () => {
		let signal: AbortSignal | undefined;
		vi.mocked(api.downloadBlob)
			.mockImplementationOnce(
				(_path, opts) =>
					new Promise<void>((_, reject) => {
						signal = opts?.signal;
						opts?.signal?.addEventListener('abort', () => reject(opts.signal?.reason));
					}),
			)
			.mockRejectedValueOnce(new TypeError('network error'));
		const running = exportDownload.start('JSON export', '/users/export', { format: 'json' });
		await backupDownload.start('backup.dump', '/admin/backups/download', { filename: 'backup.dump' });
		expect(backupDownload.phase).toBe('failed');

		clearDownloads();
		await running;
		expect(signal?.aborted).toBe(true);
		expect(exportDownload.phase).toBe('idle');
		expect(backupDownload.phase).toBe('idle');
	});
});
