import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { get } from 'svelte/store';
import { api, READ_TIMEOUT_MS, timedFetch } from '#lib/api.ts';
import { serverUnreachable } from '#lib/stores/connection.ts';
import { hangingFetch, jsonResponse } from './fixtures/response.ts';
import { track } from './fixtures/promise.ts';

const originalFetch = globalThis.fetch;

beforeEach(() => {
	vi.useFakeTimers();
	serverUnreachable.set(false);
});

afterEach(() => {
	globalThis.fetch = originalFetch;
	vi.useRealTimers();
});

describe('an error answer', () => {
	it('says what is wrong when a body is too large, as the 413 is plain text', async () => {
		globalThis.fetch = async () => new Response('Content Too Large', { status: 413 });
		const failure = api.postMultipart('/admin/backups/upload', new FormData()).catch((err: unknown) => err);
		expect(await failure).toMatchObject({ status: 413, detail: 'That is too large to send.' });
	});
});

describe('api read timeout', () => {
	it('gives up on a read the server never answers, with a TimeoutError', async () => {
		globalThis.fetch = hangingFetch;
		const failure = api.get('/jobs/mine').catch((err: unknown) => err);
		const state = track(failure);

		await vi.advanceTimersByTimeAsync(READ_TIMEOUT_MS - 1);
		expect(state()).toBe('pending');
		await vi.advanceTimersByTimeAsync(1);
		expect(await failure).toMatchObject({ name: 'TimeoutError' });
		expect(get(serverUnreachable)).toBe(true);
	});

	it('lets a body take as long as it needs once the headers are in', async () => {
		globalThis.fetch = async (_input, init) => ({
			...jsonResponse(null),
			json: () =>
				new Promise((resolve, reject) => {
					const id = setTimeout(() => resolve({ rows: 1 }), READ_TIMEOUT_MS + 10_000);
					init?.signal?.addEventListener('abort', () => {
						clearTimeout(id);
						reject(init.signal?.reason);
					});
				}),
		}) as Response;

		const read = api.get('/browse/galaxy');
		await vi.advanceTimersByTimeAsync(READ_TIMEOUT_MS + 10_000);
		expect(await read).toEqual({ rows: 1 });
	});

	it('gives up on a timedFetch the server never answers', async () => {
		globalThis.fetch = hangingFetch;
		const failure = timedFetch('/maintenance/status').catch((err: unknown) => err);

		await vi.advanceTimersByTimeAsync(READ_TIMEOUT_MS);
		expect(await failure).toMatchObject({ name: 'TimeoutError' });
	});

	it("stops a read when the caller's signal aborts", async () => {
		globalThis.fetch = hangingFetch;
		const controller = new AbortController();
		const failure = api.get('/jobs/mine', { signal: controller.signal }).catch((err: unknown) => err);

		controller.abort();
		expect(await failure).toMatchObject({ name: 'AbortError' });
	});

	it("stops a read whose caller's signal has already aborted", async () => {
		globalThis.fetch = hangingFetch;
		const controller = new AbortController();
		controller.abort();

		const failure = api.get('/jobs/mine', { signal: controller.signal }).catch((err: unknown) => err);
		expect(await failure).toMatchObject({ name: 'AbortError' });
	});

	it("stops a write when the caller's signal aborts", async () => {
		globalThis.fetch = hangingFetch;
		const controller = new AbortController();
		const failure = api
			.post('/admin/backups', {}, { signal: controller.signal })
			.catch((err: unknown) => err);

		controller.abort();
		expect(await failure).toMatchObject({ name: 'AbortError' });
	});

	it("stops a timedFetch when the caller's signal aborts", async () => {
		globalThis.fetch = hangingFetch;
		const controller = new AbortController();
		const failure = timedFetch('/maintenance/status', { signal: controller.signal }).catch(
			(err: unknown) => err,
		);

		controller.abort();
		expect(await failure).toMatchObject({ name: 'AbortError' });
	});

	it('never times out a write, which may still go through on the server', async () => {
		globalThis.fetch = hangingFetch;
		const state = track(api.post('/admin/backups/restore', { confirm: 'admin' }));

		await vi.advanceTimersByTimeAsync(2 * READ_TIMEOUT_MS);
		expect(state()).toBe('pending');
	});

	it('never times out a download, whose file may be built whole before the first byte', async () => {
		globalThis.fetch = hangingFetch;
		const state = track(api.downloadBlob('/users/export'));

		await vi.advanceTimersByTimeAsync(2 * READ_TIMEOUT_MS);
		expect(state()).toBe('pending');
	});

	it('gives up on a write that opts in', async () => {
		globalThis.fetch = hangingFetch;
		const failure = api
			.post('/auth/refresh', undefined, { timeoutMs: READ_TIMEOUT_MS })
			.catch((err: unknown) => err);

		await vi.advanceTimersByTimeAsync(READ_TIMEOUT_MS);
		expect(await failure).toMatchObject({ name: 'TimeoutError' });
	});
});

describe('serverUnreachable', () => {
	it('is set by a connection that fails, on a write with no timeout too', async () => {
		globalThis.fetch = () => Promise.reject(new TypeError('Failed to fetch'));
		await api.post('/admin/backups').catch(() => {});
		expect(get(serverUnreachable)).toBe(true);
	});

	it("is left alone by a caller's abort, even one with a TimeoutError of its own", async () => {
		globalThis.fetch = hangingFetch;
		const controller = new AbortController();
		const failure = api.get('/jobs/mine', { signal: controller.signal }).catch(() => {});
		// What poll's run limit aborts with.
		controller.abort(new DOMException('The poll gave up on a run.', 'TimeoutError'));
		await failure;
		expect(get(serverUnreachable)).toBe(false);
	});

	it('is left alone by a failure the server answered another request during', async () => {
		globalThis.fetch = vi.fn().mockImplementationOnce(hangingFetch).mockResolvedValue(jsonResponse({}));
		const stale = api.get('/jobs/mine').catch(() => {});
		await api.get('/maintenance/status');

		await vi.advanceTimersByTimeAsync(READ_TIMEOUT_MS);
		await stale;
		expect(get(serverUnreachable)).toBe(false);
	});

	it('is cleared by the next response, an error status included', async () => {
		serverUnreachable.set(true);
		globalThis.fetch = () => Promise.resolve(jsonResponse({ detail: 'boom' }, 500));
		await api.get('/jobs/mine').catch(() => {});
		expect(get(serverUnreachable)).toBe(false);
	});
});
