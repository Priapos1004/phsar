import { PUBLIC_API_BASE_URL as API_URL } from '$app/env/public';
import { get } from 'svelte/store';
import { token } from '#lib/stores/auth.ts';
import { serverUnreachable } from '#lib/stores/connection.ts';
import { bumpMaintenanceRefresh } from '#lib/stores/maintenance.ts';
import { triggerBlobDownload } from '#lib/utils/download.ts';
import { isAuthPage } from '#lib/utils/returnTo.ts';
import { captureReturnTarget } from '#lib/utils/resumeSession.ts';

class ApiError extends Error {
	status: number;
	detail: string;

	constructor(status: number, detail: string) {
		super(detail);
		this.name = 'ApiError';
		this.status = status;
		this.detail = detail;
		Object.setPrototypeOf(this, ApiError.prototype);
	}
}

function getAuthHeaders(): Record<string, string> {
	const t = get(token);
	if (!t) return {};
	return { Authorization: `Bearer ${t}` };
}

async function handleResponse<T>(res: Response): Promise<T> {
	if (!res.ok) {
		let detail = `Request failed with status ${res.status}`;
		let maintenance = false;
		try {
			const body = await res.json();
			if (typeof body.detail === 'string') {
				detail = body.detail;
			} else if (Array.isArray(body.detail) && body.detail.length > 0) {
				// Pydantic 422 validation errors: [{msg, loc, type}, ...] — show first only
				detail = body.detail[0].msg;
			}
			if (body.maintenance === true) {
				maintenance = true;
			}
		} catch {
			// response body wasn't JSON
		}
		if (maintenance) {
			// Backend is gated during a maintenance window (sweep or restore).
			// The window is short, so where the user was is worth carrying through
			// the forced sign-out — captured before token.set(null), as that helper
			// requires.
			const returnTo =
				typeof window !== 'undefined' && !isAuthPage(window.location.pathname)
					? captureReturnTarget(new URL(window.location.href))
					: null;
			// Bump the banner store so it refetches /maintenance/status in
			// ms instead of waiting out the banner's poll interval — needed for
			// the case where the user is already token-less (login submit),
			// since token.set(null) → null isn't a real transition and won't
			// fire its subscriber.
			token.set(null);
			bumpMaintenanceRefresh();
			if (returnTo) window.location.href = returnTo;
		}
		// A plain 401 deliberately gets no global handler — it just throws for the
		// caller to deal with. Redirecting here would break the idle-timeout flow:
		// SessionTimeoutBanner shows a countdown and then a dialog, and a background
		// poll (the bell above all) that happened to hit a 401 on the just-expired
		// token would hard-navigate to /login first, throwing the user out
		// mid-countdown instead of offering the dialog. The bell stops polling on its
		// own 401. The gap that leaves — a token the server rejects before its `exp`
		// runs out — is argued in +layout.ts.
		throw new ApiError(res.status, detail);
	}
	if (res.status === 204) {
		return undefined as T;
	}
	return res.json();
}

export function parseContentDispositionFilename(header: string | null): string | undefined {
	if (!header) return undefined;
	// RFC 5987 form (filename*=UTF-8''percent-encoded) wins over plain filename when both are present
	const star = /filename\*=\s*(?:UTF-8'')?"?([^";]+)"?/i.exec(header);
	if (star) {
		try {
			return decodeURIComponent(star[1].trim());
		} catch {
			/* fall through */
		}
	}
	const plain = /filename="?([^";]+)"?/i.exec(header);
	return plain?.[1].trim();
}

interface RequestOptions {
	/** Encoded into the query string: frontend.md's stack conventions say what goes here. */
	params?: URLSearchParams | Record<string, string>;
	/**
	 * A timed request leaves an abort listener on this signal until it fires, so a signal lives
	 * only as long as the requests it serves (`poll` makes one per run), never a component's
	 * lifetime.
	 */
	signal?: AbortSignal;
	/** See `READ_TIMEOUT_MS`. */
	timeoutMs?: number;
}

function apiUrl(path: string, options?: RequestOptions): string {
	const query = new URLSearchParams(options?.params).toString();
	return query ? `${API_URL}${path}?${query}` : `${API_URL}${path}`;
}

/**
 * How long a read waits for the server to start answering before it gives up, so a request
 * that never answers can't stall a page or a poll for good. The backend doesn't stop a
 * request's work when the client gives up on it, so a write that timed out may still have
 * gone through, and reporting it as failed could be wrong; another method that is safe to
 * give up on can opt in through `timeoutMs`. A download takes none either: its file may be
 * built whole before the first byte, as the user export's is, with the user watching. It
 * bounds the wait for the headers only, so a large body on a slow connection still arrives
 * in full.
 */
export const READ_TIMEOUT_MS = 30_000;

// Counted so a read left on a dead connection, failing after the server answered another
// request, doesn't set the store again.
let answers = 0;

/**
 * The one place a request goes out, so the options apply the same way to every method. The
 * timeout's clock is a `setTimeout`, not `AbortSignal.timeout`: vitest's fake timers don't
 * reach the latter under jsdom, so no test could drive it. A caller's signal is forwarded
 * into the timeout's rather than merged with `AbortSignal.any`, which needs Safari 17.4;
 * merge them once the build target (Vite's default, unset in `vite.config.ts`) reaches it. It
 * also records whether the server answers, in `serverUnreachable`.
 */
async function send(path: string, init: RequestInit, options?: RequestOptions): Promise<Response> {
	let signal = options?.signal;
	let timeout: DOMException | undefined;
	let id: ReturnType<typeof setTimeout> | undefined;
	if (options?.timeoutMs !== undefined) {
		const caller = signal;
		const limit = new AbortController();
		if (caller?.aborted) limit.abort(caller.reason);
		caller?.addEventListener('abort', () => limit.abort(caller.reason), { once: true });
		timeout = new DOMException('The server took too long to answer.', 'TimeoutError');
		id = setTimeout(() => limit.abort(timeout), options.timeoutMs);
		signal = limit.signal;
	}
	const answersAtStart = answers;
	try {
		const res = await fetch(apiUrl(path, options), { ...init, signal });
		answers++;
		serverUnreachable.set(false);
		return res;
	} catch (err) {
		// Who stopped it is read off the signal, which keeps its first abort's reason, never off the
		// error: a caller may abort with any reason, a poll's run limit with a TimeoutError of its own.
		const unanswered = !signal?.aborted || signal.reason === timeout;
		if (unanswered && answers === answersAtStart) serverUnreachable.set(true);
		throw err;
	} finally {
		clearTimeout(id);
	}
}

/** A read with the default timeout, for a caller that must skip `handleResponse`. */
export function timedFetch(path: string, options?: Pick<RequestOptions, 'signal'>): Promise<Response> {
	return send(path, {}, { ...options, timeoutMs: READ_TIMEOUT_MS });
}

async function jsonRequest<T>(method: string, path: string, body?: unknown, options?: RequestOptions): Promise<T> {
	const headers = { 'Content-Type': 'application/json', ...getAuthHeaders() };
	return handleResponse<T>(await send(path, { method, headers, body: body ? JSON.stringify(body) : undefined }, options));
}

export const api = {
	async get<T = unknown>(path: string, options?: RequestOptions): Promise<T> {
		const timeoutMs = options?.timeoutMs ?? READ_TIMEOUT_MS;
		return handleResponse<T>(await send(path, { headers: getAuthHeaders() }, { ...options, timeoutMs }));
	},

	async post<T = unknown>(path: string, body?: unknown, options?: RequestOptions): Promise<T> {
		return jsonRequest<T>('POST', path, body, options);
	},

	async postForm<T = unknown>(path: string, body: URLSearchParams, options?: RequestOptions): Promise<T> {
		const headers = { 'Content-Type': 'application/x-www-form-urlencoded', ...getAuthHeaders() };
		return handleResponse<T>(await send(path, { method: 'POST', headers, body }, options));
	},

	async put<T = unknown>(path: string, body?: unknown, options?: RequestOptions): Promise<T> {
		return jsonRequest<T>('PUT', path, body, options);
	},

	async patch<T = unknown>(path: string, body?: unknown, options?: RequestOptions): Promise<T> {
		return jsonRequest<T>('PATCH', path, body, options);
	},

	/** A DELETE rarely carries a body, so it rides in the options rather than holding a position. */
	async del<T = void>(path: string, options?: RequestOptions & { body?: unknown }): Promise<T> {
		return jsonRequest<T>('DELETE', path, options?.body, options);
	},

	/**
	 * No filename argument: an endpoint downloaded through this sends Content-Disposition, which
	 * main.py exposes to CORS. `onProgress` hears once when the headers are in and again after
	 * each chunk. Its total is `Content-Length`, or null when that is missing or the body is
	 * compressed: a compressed body's `Content-Length` is the compressed size while the stream
	 * yields the decoded bytes, and main.py exposes Content-Encoding so this can tell.
	 *
	 * The whole file is held as a Blob until it is saved, so the largest it can take is whatever
	 * the browser will hold for one tab. The way past that is a native download through a
	 * short-lived signed URL.
	 */
	async downloadBlob(
		path: string,
		options?: RequestOptions & { onProgress?: (received: number, total: number | null) => void },
	): Promise<void> {
		const res = await send(path, { headers: getAuthHeaders() }, options);
		if (!res.ok) {
			await handleResponse(res);
			return;
		}
		const encoding = res.headers.get('Content-Encoding');
		const length = Number(res.headers.get('Content-Length'));
		const total = (!encoding || encoding === 'identity') && length > 0 ? length : null;
		let received = 0;
		options?.onProgress?.(received, total);
		// Counted on the way through, and the browser builds the Blob, so the file isn't held twice.
		const counted = res.body?.pipeThrough(
			new TransformStream<Uint8Array, Uint8Array>({
				transform(chunk, controller) {
					received += chunk.byteLength;
					options?.onProgress?.(received, total);
					controller.enqueue(chunk);
				},
			}),
		);
		const type = res.headers.get('Content-Type') ?? '';
		const blob = await new Response(counted, { headers: { 'Content-Type': type } }).blob();
		// A cancel after the last chunk errors nothing, as the body has ended.
		options?.signal?.throwIfAborted();
		triggerBlobDownload(blob, parseContentDispositionFilename(res.headers.get('Content-Disposition')));
	},

	async postMultipart<T = unknown>(path: string, formData: FormData, options?: RequestOptions): Promise<T> {
		return handleResponse<T>(await send(path, { method: 'POST', headers: getAuthHeaders(), body: formData }, options));
	},
};

export { ApiError };
