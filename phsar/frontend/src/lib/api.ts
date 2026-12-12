import { PUBLIC_API_BASE_URL as API_URL } from '$app/env/public';
import { get } from 'svelte/store';
import { token } from '#lib/stores/auth.ts';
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

async function jsonRequest<T>(method: string, path: string, body?: unknown): Promise<T> {
	const res = await fetch(`${API_URL}${path}`, {
		method,
		headers: {
			'Content-Type': 'application/json',
			...getAuthHeaders(),
		},
		body: body ? JSON.stringify(body) : undefined,
	});
	return handleResponse<T>(res);
}

export const api = {
	async get<T = unknown>(path: string, options?: { params?: URLSearchParams }): Promise<T> {
		const url = options?.params ? `${API_URL}${path}?${options.params}` : `${API_URL}${path}`;
		const res = await fetch(url, {
			headers: getAuthHeaders(),
		});
		return handleResponse<T>(res);
	},

	async post<T = unknown>(path: string, body?: unknown): Promise<T> {
		return jsonRequest<T>('POST', path, body);
	},

	async postForm<T = unknown>(path: string, body: URLSearchParams): Promise<T> {
		const res = await fetch(`${API_URL}${path}`, {
			method: 'POST',
			headers: {
				'Content-Type': 'application/x-www-form-urlencoded',
				...getAuthHeaders(),
			},
			body,
		});
		return handleResponse<T>(res);
	},

	async put<T = unknown>(path: string, body?: unknown): Promise<T> {
		return jsonRequest<T>('PUT', path, body);
	},

	async patch<T = unknown>(path: string, body?: unknown): Promise<T> {
		return jsonRequest<T>('PATCH', path, body);
	},

	async del<T = void>(path: string, body?: unknown): Promise<T> {
		return jsonRequest<T>('DELETE', path, body);
	},

	async downloadBlob(path: string, filename?: string): Promise<void> {
		const res = await fetch(`${API_URL}${path}`, { headers: getAuthHeaders() });
		if (!res.ok) {
			await handleResponse(res);
			return;
		}
		const blob = await res.blob();
		triggerBlobDownload(
			blob,
			filename ?? parseContentDispositionFilename(res.headers.get('Content-Disposition')),
		);
	},

	async postMultipart<T = unknown>(path: string, formData: FormData): Promise<T> {
		const res = await fetch(`${API_URL}${path}`, {
			method: 'POST',
			headers: getAuthHeaders(),
			body: formData,
		});
		return handleResponse<T>(res);
	},
};

export { ApiError };
