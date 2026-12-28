import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/svelte';
import DeleteCandidatesCard from '#lib/components/DeleteCandidatesCard.svelte';
import type { DeleteCandidateListItem } from '#lib/types/api.ts';
import { bumpCurationRefresh } from '#lib/stores/jobs.ts';
import { jsonResponse } from './fixtures/response.ts';

vi.mock('#lib/stores/auth.ts', async () => {
	const { writable } = await import('svelte/store');
	return { token: writable('fake-token') };
});

function makeCandidate(title: string): DeleteCandidateListItem {
	return {
		uuid: `uuid-${title}`,
		detected_by: 'low_signal',
		created_at: '2026-12-28T10:00:00Z',
		dismissed_at: null,
		mal_id: 1,
		title,
		name_eng: null,
		name_jap: null,
		media_uuid: `media-${title}`,
		anime_title: title,
		anime_media_count: 1,
		scored_by: 3,
		media_type: 'TV',
		rating_count: 0,
		watchlist_count: 0,
	};
}

describe('DeleteCandidatesCard', () => {
	const originalFetch = globalThis.fetch;
	/** What the backend's queue holds; each list request answers with it as it is then. */
	let queue: DeleteCandidateListItem[];
	/** When set, takes over the list requests, so a test can answer them late. */
	let answerList: (() => Promise<Response>) | null;

	const isList = (url: unknown) => String(url).endsWith('/admin/delete-candidates');

	beforeEach(() => {
		queue = [makeCandidate('Withdrawn'), makeCandidate('Staying')];
		answerList = null;
		globalThis.fetch = vi.fn(async (url: string) => {
			if (!isList(url)) return jsonResponse({ inserted: 0 });
			return answerList ? answerList() : jsonResponse(queue);
		}) as typeof fetch;
	});

	afterEach(() => {
		globalThis.fetch = originalFetch;
		vi.clearAllMocks();
	});

	it('follows an action on another curation card', async () => {
		render(DeleteCandidatesCard);
		await vi.waitFor(() => expect(screen.getByText('Withdrawn')).toBeInTheDocument());

		// A merge took one entry into a bigger anime, and a dismissed one freed another.
		queue = [makeCandidate('Staying'), makeCandidate('Raised')];
		bumpCurationRefresh();

		await vi.waitFor(() => expect(screen.getByText('Raised')).toBeInTheDocument());
		expect(screen.queryByText('Withdrawn')).not.toBeInTheDocument();
		expect(screen.getByText('Staying')).toBeInTheDocument();
	});

	it('drops what a re-run withdrew even when it raised nothing', async () => {
		render(DeleteCandidatesCard);
		await vi.waitFor(() => expect(screen.getByText('Withdrawn')).toBeInTheDocument());

		queue = [makeCandidate('Staying')];
		await fireEvent.click(screen.getByRole('button', { name: 'Re-run delete detection' }));

		await vi.waitFor(() => expect(screen.queryByText('Withdrawn')).not.toBeInTheDocument());
		expect(screen.getByText('No new candidates found.')).toBeInTheDocument();
	});

	it('ignores an older reload that answers last', async () => {
		render(DeleteCandidatesCard);
		await vi.waitFor(() => expect(screen.getByText('Withdrawn')).toBeInTheDocument());

		const answers: ((list: DeleteCandidateListItem[]) => void)[] = [];
		answerList = () => new Promise((resolve) => answers.push((list) => resolve(jsonResponse(list))));
		bumpCurationRefresh();
		bumpCurationRefresh();
		await vi.waitFor(() => expect(answers).toHaveLength(2));

		answers[1]([makeCandidate('Staying')]);
		await vi.waitFor(() => expect(screen.queryByText('Withdrawn')).not.toBeInTheDocument());
		answers[0]([makeCandidate('Withdrawn'), makeCandidate('Staying')]);
		await new Promise((resolve) => setTimeout(resolve));
		expect(screen.queryByText('Withdrawn')).not.toBeInTheDocument();
	});
});
