import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/svelte';
import CompletionStatusCard from '#lib/components/admin/CompletionStatusCard.svelte';
import { api } from '#lib/api.ts';
import { fetchAnimeSearchResults } from '#lib/utils/search.ts';
import type { AnimeSearchResult, FinishedAnimeItem } from '#lib/types/api.ts';

vi.mock('#lib/api.ts', () => ({
	api: { get: vi.fn(), post: vi.fn(), del: vi.fn() },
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

vi.mock('#lib/utils/search.ts', () => ({ fetchAnimeSearchResults: vi.fn() }));

const ANIME_UUID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';

function summary(): FinishedAnimeItem {
	return {
		uuid: ANIME_UUID,
		title: 'Finished Anime',
		name_eng: null,
		name_jap: null,
		cover_image: null,
		marked_by_username: 'admin',
		marked_at: '2026-06-21T10:00:00Z',
	};
}

describe('CompletionStatusCard', () => {
	beforeEach(() => {
		vi.mocked(api.get).mockResolvedValue([summary()]);
		vi.mocked(api.post).mockResolvedValue(undefined);
		vi.mocked(api.del).mockResolvedValue(undefined);
		vi.mocked(fetchAnimeSearchResults).mockResolvedValue([]);
	});

	it('lists currently-marked anime on mount', async () => {
		render(CompletionStatusCard);
		await waitFor(() => expect(screen.getByText('Finished Anime')).toBeInTheDocument());
		expect(api.get).toHaveBeenCalledWith('/admin/finished-anime');
	});

	it('arms on first click without deleting, then unmarks on confirm', async () => {
		render(CompletionStatusCard);
		await waitFor(() => expect(screen.getByText('Finished Anime')).toBeInTheDocument());

		// First click only arms the guard — no DELETE yet.
		await fireEvent.click(screen.getByLabelText('Remove story-complete flag'));
		expect(api.del).not.toHaveBeenCalled();

		// The armed button now asks for confirmation; the second click removes.
		await fireEvent.click(screen.getByLabelText('Confirm: Remove story-complete flag'));
		expect(api.del).toHaveBeenCalledWith('/admin/finished-anime', {
			params: { anime_uuid: ANIME_UUID },
		});
	});

	it("keeps the latest query's results when an earlier query answers last", async () => {
		const hit = (uuid: string, title: string) =>
			({ uuid, title, name_eng: null, name_jap: null, cover_image: null }) as unknown as AnimeSearchResult;
		let answerFirst!: (rows: AnimeSearchResult[]) => void;
		vi.mocked(fetchAnimeSearchResults)
			.mockReturnValueOnce(new Promise((resolve) => (answerFirst = resolve)))
			.mockResolvedValueOnce([hit('b', 'Naruto Shippuden')]);
		vi.useFakeTimers();
		try {
			render(CompletionStatusCard);
			const field = screen.getByPlaceholderText('Search anime…');

			// Each input waits out the search's debounce.
			await fireEvent.input(field, { target: { value: 'nar' } });
			await vi.advanceTimersByTimeAsync(300);
			await fireEvent.input(field, { target: { value: 'naruto' } });
			await vi.advanceTimersByTimeAsync(300);
			expect(fetchAnimeSearchResults).toHaveBeenCalledTimes(2);
			expect(screen.getByText('Naruto Shippuden')).toBeInTheDocument();

			answerFirst([hit('a', 'Nara Story')]);
			await vi.advanceTimersByTimeAsync(0);
			expect(screen.queryByText('Nara Story')).not.toBeInTheDocument();
			expect(screen.getByText('Naruto Shippuden')).toBeInTheDocument();
		} finally {
			vi.useRealTimers();
		}
	});
});
