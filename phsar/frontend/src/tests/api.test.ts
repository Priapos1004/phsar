import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api, READ_TIMEOUT_MS, timedFetch } from '#lib/api.ts';
import { hangingFetch, jsonResponse } from './fixtures/response.ts';

function track(promise: Promise<unknown>): () => 'pending' | 'settled' {
	let state: 'pending' | 'settled' = 'pending';
	promise.then(
		() => (state = 'settled'),
		() => (state = 'settled'),
	);
	return () => state;
}

describe('api read timeout', () => {
	const originalFetch = globalThis.fetch;

	beforeEach(() => {
		vi.useFakeTimers();
	});

	afterEach(() => {
		globalThis.fetch = originalFetch;
		vi.useRealTimers();
	});

	it('gives up on a read the server never answers, with a TimeoutError', async () => {
		globalThis.fetch = hangingFetch;
		const failure = api.get('/jobs/mine').catch((err: unknown) => err);
		const state = track(failure);

		await vi.advanceTimersByTimeAsync(READ_TIMEOUT_MS - 1);
		expect(state()).toBe('pending');
		await vi.advanceTimersByTimeAsync(1);
		expect(await failure).toMatchObject({ name: 'TimeoutError' });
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

	it('never times out a write, which may still go through on the server', async () => {
		globalThis.fetch = hangingFetch;
		const state = track(api.post('/admin/backups/restore', { confirm: 'admin' }));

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
