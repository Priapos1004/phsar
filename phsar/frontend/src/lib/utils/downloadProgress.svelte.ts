import { api, ApiError } from '#lib/api.ts';

/**
 * One download at a time, with what `DownloadProgressBar` shows of it. A failure stays here
 * until it is dismissed or the next download starts, so the bar shows how far it got; a
 * cancel ends quietly. `start` never throws, so a caller has no catch of its own.
 *
 * No teardown on unmount; `stores/downloads.ts`, which keeps each screen's, says why.
 */
export class DownloadProgress {
	label = $state('');
	phase = $state<'idle' | 'waiting' | 'receiving' | 'failed'>('idle');
	received = $state(0);
	total = $state<number | null>(null);
	/** The server's reason for a failure, or null when the connection was lost: anything the
	 *  server sent arrives as an `ApiError`, before the headers. */
	error = $state<string | null>(null);
	#controller: AbortController | undefined;

	get active(): boolean {
		return this.phase === 'waiting' || this.phase === 'receiving';
	}

	async start(label: string, path: string, params: Record<string, string>): Promise<void> {
		if (this.active) return;
		const controller = new AbortController();
		this.#controller = controller;
		this.label = label;
		this.phase = 'waiting';
		this.received = 0;
		this.total = null;
		this.error = null;
		try {
			await api.downloadBlob(path, {
				params,
				signal: controller.signal,
				onProgress: (received, total) => {
					this.phase = 'receiving';
					this.received = received;
					this.total = total;
				},
			});
			this.phase = 'idle';
		} catch (err) {
			// Read off the signal, as api.ts's `send` does: the error a cancel throws depends on
			// whether the headers were in.
			if (controller.signal.aborted) {
				this.phase = 'idle';
			} else {
				this.phase = 'failed';
				this.error = err instanceof ApiError ? err.detail : null;
			}
		}
	}

	cancel() {
		this.#controller?.abort();
	}

	dismiss() {
		if (this.phase === 'failed') this.phase = 'idle';
	}

	/** Leaves nothing behind: a running download is cancelled (and ends idle), a failure cleared. */
	reset() {
		this.cancel();
		this.dismiss();
	}
}
