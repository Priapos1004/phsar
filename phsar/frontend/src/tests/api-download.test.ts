import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { get } from 'svelte/store';
import { api, parseContentDispositionFilename } from '#lib/api.ts';
import { serverUnreachable } from '#lib/stores/connection.ts';
import { triggerBlobDownload } from '#lib/utils/download.ts';
import { hangingFetch } from './fixtures/response.ts';

// jsdom has no URL.createObjectURL, and the save is what these tests look for.
vi.mock('#lib/utils/download.ts', () => ({ triggerBlobDownload: vi.fn() }));

describe('parseContentDispositionFilename', () => {
	it('returns undefined when header is null', () => {
		expect(parseContentDispositionFilename(null)).toBeUndefined();
	});

	it('returns undefined when header has no filename', () => {
		expect(parseContentDispositionFilename('attachment')).toBeUndefined();
	});

	it('parses quoted filename', () => {
		expect(
			parseContentDispositionFilename('attachment; filename="phsar_export_sam_2026_04_19.json"'),
		).toBe('phsar_export_sam_2026_04_19.json');
	});

	it('parses unquoted filename', () => {
		expect(parseContentDispositionFilename('attachment; filename=backup.dump')).toBe('backup.dump');
	});

	it('is case-insensitive for the filename key', () => {
		expect(parseContentDispositionFilename('ATTACHMENT; FileName="dump.sql"')).toBe('dump.sql');
	});

	it('decodes RFC 5987 UTF-8 percent-encoded filename', () => {
		expect(
			parseContentDispositionFilename("attachment; filename*=UTF-8''caf%C3%A9.csv"),
		).toBe('café.csv');
	});

	it('prefers RFC 5987 filename* over plain filename', () => {
		expect(
			parseContentDispositionFilename(
				"attachment; filename=\"ascii.csv\"; filename*=UTF-8''caf%C3%A9.csv",
			),
		).toBe('café.csv');
	});

	it('falls back to plain filename when RFC 5987 percent-encoding is malformed', () => {
		expect(
			parseContentDispositionFilename(
				"attachment; filename=\"fallback.json\"; filename*=UTF-8''%E0%A4.json",
			),
		).toBe('fallback.json');
	});
});

/** A fetch answering at once with these chunk sizes as its body. `open` leaves the body
 *  unfinished. An abort errors the body as the real one does, which is how a cancel reaches a
 *  download whose headers are in. */
function streamFetch(sizes: number[], headers: Record<string, string>, { open = false } = {}): typeof fetch {
	return async (_input, init) => {
		const body = new ReadableStream<Uint8Array>({
			start(controller) {
				for (const n of sizes) controller.enqueue(new Uint8Array(n));
				if (!open) controller.close();
				init?.signal?.addEventListener('abort', () => controller.error(init.signal?.reason));
			},
		});
		return new Response(body, { headers });
	};
}

describe('downloadBlob', () => {
	const originalFetch = globalThis.fetch;

	beforeEach(() => {
		vi.mocked(triggerBlobDownload).mockClear();
		serverUnreachable.set(false);
	});

	afterEach(() => {
		globalThis.fetch = originalFetch;
	});

	it.each<Record<string, string>>([{}, { 'Content-Encoding': 'identity' }])(
		'reports progress against Content-Length (%o) and saves the file',
		async (encoding) => {
			globalThis.fetch = streamFetch([4, 2], {
				...encoding,
				'Content-Length': '6',
				'Content-Disposition': 'attachment; filename="b.dump"',
			});
			const onProgress = vi.fn();

			await api.downloadBlob('/admin/backups/download', { onProgress });
			expect(onProgress.mock.calls).toEqual([
				[0, 6],
				[4, 6],
				[6, 6],
			]);
			expect(triggerBlobDownload).toHaveBeenCalledOnce();
			const [blob, filename] = vi.mocked(triggerBlobDownload).mock.calls[0];
			expect(blob.size).toBe(6);
			expect(filename).toBe('b.dump');
		},
	);

	it('reports no total when the response carries no Content-Length', async () => {
		globalThis.fetch = streamFetch([4, 2], {});
		const onProgress = vi.fn();

		await api.downloadBlob('/admin/backups/download', { onProgress });
		expect(onProgress.mock.calls).toEqual([
			[0, null],
			[4, null],
			[6, null],
		]);
	});

	it('reports no total for a compressed body, whose Content-Length is the compressed size', async () => {
		globalThis.fetch = streamFetch([4, 2], { 'Content-Encoding': 'gzip', 'Content-Length': '3' });
		const onProgress = vi.fn();

		await api.downloadBlob('/users/export', { onProgress });
		expect(onProgress.mock.calls).toEqual([
			[0, null],
			[4, null],
			[6, null],
		]);
	});

	it('saves nothing when cancelled partway through', async () => {
		globalThis.fetch = streamFetch([4], { 'Content-Length': '6' }, { open: true });
		const controller = new AbortController();
		const onProgress = vi.fn((received: number) => {
			if (received === 4) controller.abort();
		});

		const failure = api
			.downloadBlob('/admin/backups/download', { signal: controller.signal, onProgress })
			.catch((err: unknown) => err);
		expect(await failure).toMatchObject({ name: 'AbortError' });
		expect(triggerBlobDownload).not.toHaveBeenCalled();
	});

	it('saves nothing when cancelled after the last chunk', async () => {
		globalThis.fetch = streamFetch([4, 2], { 'Content-Length': '6' });
		const controller = new AbortController();
		const onProgress = vi.fn((received: number) => {
			if (received === 6) controller.abort();
		});

		const failure = api
			.downloadBlob('/admin/backups/download', { signal: controller.signal, onProgress })
			.catch((err: unknown) => err);
		expect(await failure).toMatchObject({ name: 'AbortError' });
		expect(triggerBlobDownload).not.toHaveBeenCalled();
	});

	it('leaves serverUnreachable alone when cancelled before the headers', async () => {
		globalThis.fetch = hangingFetch;
		const controller = new AbortController();
		const failure = api.downloadBlob('/users/export', { signal: controller.signal }).catch((err: unknown) => err);

		controller.abort();
		expect(await failure).toMatchObject({ name: 'AbortError' });
		expect(get(serverUnreachable)).toBe(false);
	});
});
