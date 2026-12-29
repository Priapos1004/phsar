import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/svelte';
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
	/** What every other request answers. */
	let answerAction: () => Response;

	const isList = (url: unknown) => String(url).endsWith('/admin/delete-candidates');

	beforeEach(() => {
		queue = [makeCandidate('Withdrawn'), makeCandidate('Staying')];
		answerList = null;
		answerAction = () => jsonResponse({ inserted: 0 });
		globalThis.fetch = vi.fn(async (url: string) => {
			if (!isList(url)) return answerAction();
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

		// The note is about that run, so it goes once an action elsewhere changes the queue.
		queue = [makeCandidate('Staying'), makeCandidate('Raised')];
		bumpCurationRefresh();
		await vi.waitFor(() => expect(screen.getByText('Raised')).toBeInTheDocument());
		expect(screen.queryByText('No new candidates found.')).not.toBeInTheDocument();
	});

	async function confirmDelete() {
		render(DeleteCandidatesCard, { context: new Map([['username', () => 'admin']]) });
		await vi.waitFor(() => expect(screen.getByText('Withdrawn')).toBeInTheDocument());
		await fireEvent.click(screen.getAllByRole('button', { name: /^delete$/i })[0]);
		await fireEvent.input(await screen.findByLabelText(/type your admin username/i), { target: { value: 'admin' } });
		await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: /^delete$/i }));
	}

	it('closes the delete dialog when its row was withdrawn meanwhile', async () => {
		answerAction = () => {
			queue = [makeCandidate('Staying')];
			return jsonResponse({ detail: "Delete candidate not found: 'x'." }, 404);
		};
		await confirmDelete();

		await vi.waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
		expect(screen.getByText('That candidate is no longer pending.')).toBeInTheDocument();
		await vi.waitFor(() => expect(screen.queryByText('Withdrawn')).not.toBeInTheDocument());
	});

	it.each(['keep', 'delete'])("keeps another row's failed %s out of the delete dialog", async (action) => {
		let fail = () => {};
		globalThis.fetch = vi.fn(async (url: string) =>
			isList(url)
				? jsonResponse(queue)
				: new Promise<Response>((resolve) => (fail = () => resolve(jsonResponse({ detail: 'Refused.' }, 400)))),
		) as typeof fetch;
		if (action === 'delete') {
			await confirmDelete();
			await fireEvent.click(screen.getByRole('button', { name: /close/i }));
			await vi.waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
		} else {
			render(DeleteCandidatesCard, { context: new Map([['username', () => 'admin']]) });
			await vi.waitFor(() => expect(screen.getByText('Withdrawn')).toBeInTheDocument());
			await fireEvent.click(screen.getAllByRole('button', { name: /^keep$/i })[0]);
			await fireEvent.click(screen.getByRole('button', { name: /confirm keep/i }));
		}
		// The second row's: a row showing its confirm pair has no Delete.
		await fireEvent.click(screen.getAllByRole('button', { name: /^delete$/i }).at(-1)!);
		const dialog = await screen.findByRole('dialog');

		fail();

		await vi.waitFor(() => expect(screen.getByText('Refused.')).toBeInTheDocument());
		await new Promise((resolve) => setTimeout(resolve));
		expect(within(dialog).queryByText('Refused.')).not.toBeInTheDocument();
	});

	it('keeps the delete dialog open on any other failure', async () => {
		answerAction = () => jsonResponse({ detail: 'Confirmation does not match.' }, 400);
		await confirmDelete();
		await vi.waitFor(() =>
			expect(within(screen.getByRole('dialog')).getByText('Confirmation does not match.')).toBeInTheDocument(),
		);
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
