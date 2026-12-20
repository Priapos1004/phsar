import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import WatchlistDialog from '#lib/components/WatchlistDialog.svelte';
import { api } from '#lib/api.ts';
import { tags } from '#lib/stores/tags.ts';
import type { MediaWatchlistEntry } from '#lib/types/api.ts';
import { WATCHLIST_TAG, watchlistOut } from './fixtures/watchlistOut.ts';

vi.mock('#lib/api.ts', () => ({
	api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn() },
	ApiError: class extends Error {
		status: number;
		detail: string;
		constructor(status: number, detail: string) {
			super(detail);
			this.status = status;
			this.detail = detail;
		}
	},
}));

vi.mock('#lib/stores/watchlist.ts', () => ({
	refreshWatchlist: vi.fn().mockResolvedValue(undefined),
}));

vi.mock('#lib/stores/toast.ts', () => ({ pushToast: vi.fn() }));

const MEDIA = 'm1111111-1111-1111-1111-111111111111';

describe('WatchlistDialog — opening', () => {
	beforeEach(() => {
		vi.mocked(api.get).mockReset();
		tags.set([WATCHLIST_TAG]);
	});

	// jsdom paints nothing, so these pin the wiring (the class), not what the eye sees.
	it('keeps the card hidden until the stored entry lands, so a listed media never opens as an add', async () => {
		let land!: (value: MediaWatchlistEntry) => void;
		vi.mocked(api.get).mockReturnValue(new Promise((resolve) => (land = resolve)));
		render(WatchlistDialog, { props: { open: true, mediaUuid: MEDIA } });

		await waitFor(() => expect(screen.getByRole('dialog', { hidden: true })).toHaveClass('invisible'));
		land({ entry: watchlistOut({ media_uuid: MEDIA, priority: 1 }) });
		await waitFor(() => expect(screen.getByRole('dialog')).not.toHaveClass('invisible'));
		expect(screen.getByText('Edit watchlist entry')).toBeTruthy();
	});

	it('shows the add form once the GET says the media is not listed', async () => {
		vi.mocked(api.get).mockResolvedValue({ entry: null } satisfies MediaWatchlistEntry);
		render(WatchlistDialog, { props: { open: true, mediaUuid: MEDIA } });

		await waitFor(() => expect(screen.getByRole('dialog')).not.toHaveClass('invisible'));
		expect(screen.getByText('Add to watchlist')).toBeTruthy();
	});
});

describe('WatchlistDialog — remove', () => {
	beforeEach(() => {
		vi.mocked(api.get).mockReset();
		vi.mocked(api.del).mockReset();
		tags.set([WATCHLIST_TAG]);
	});

	it('removes an entry only on a second click, once armed', async () => {
		vi.mocked(api.get).mockResolvedValue({ entry: watchlistOut({ media_uuid: MEDIA, priority: 1 }) });
		render(WatchlistDialog, { props: { open: true, mediaUuid: MEDIA } });
		await waitFor(() => expect(screen.getByRole('button', { name: /remove/i })).toBeInTheDocument());

		await fireEvent.click(screen.getByRole('button', { name: /remove/i }));
		expect(api.del).not.toHaveBeenCalled();

		await fireEvent.click(screen.getByRole('button', { name: /sure\?/i }));
		expect(api.del).toHaveBeenCalledOnce();
	});

	it('removes nothing on a double-click', async () => {
		vi.mocked(api.get).mockResolvedValue({ entry: watchlistOut({ media_uuid: MEDIA, priority: 1 }) });
		render(WatchlistDialog, { props: { open: true, mediaUuid: MEDIA } });
		await waitFor(() => expect(screen.getByRole('button', { name: /remove/i })).toBeInTheDocument());

		await fireEvent.click(screen.getByRole('button', { name: /remove/i }), { detail: 1 });
		await fireEvent.click(screen.getByRole('button', { name: /sure\?/i }), { detail: 2 });
		expect(api.del).not.toHaveBeenCalled();
	});
});
