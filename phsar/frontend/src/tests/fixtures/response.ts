/** Minimal `Response` stand-in for `globalThis.fetch` mocks.
 *
 * Here rather than per-file: the component tests that mock fetch all need the same
 * three fields, and the first one to read `headers`, `text()` or `statusText` off a
 * mocked response should have one place to add it.
 */
export function jsonResponse(body: unknown, status = 200): Response {
	return {
		ok: status >= 200 && status < 300,
		status,
		json: () => Promise.resolve(body),
	} as Response;
}

/** A `fetch` stand-in that never answers, and rejects with the signal's reason once it
 *  aborts, at once if it already has, as the real one does: what a test of a timeout or a
 *  cancel needs. */
export const hangingFetch: typeof fetch = (_input, init) =>
	new Promise((_, reject) => {
		const signal = init?.signal;
		if (signal?.aborted) reject(signal.reason);
		signal?.addEventListener('abort', () => reject(signal.reason));
	});
