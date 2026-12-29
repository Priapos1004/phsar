import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/svelte';
import MergeCandidatesCard from '#lib/components/MergeCandidatesCard.svelte';
import type { FollowingSplitMember, MergeCandidateListItem } from '#lib/types/api.ts';
import { get } from 'svelte/store';
import { bumpCurationRefresh, catalogueChanged } from '#lib/stores/jobs.ts';
import { jsonResponse } from './fixtures/response.ts';

vi.mock('#lib/stores/auth.ts', async () => {
	const { writable } = await import('svelte/store');
	return { token: writable('fake-token') };
});

const A_UUID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const B_UUID = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
const CANDIDATE_UUID = 'cccccccc-cccc-cccc-cccc-cccccccccccc';

function makeCandidate(): MergeCandidateListItem {
	return {
		uuid: CANDIDATE_UUID,
		similarity_score: 0.92,
		detected_by: 'title_studio',
		created_at: '2026-05-09T10:00:00Z',
		dismissed_at: null,
		anime_a: {
			uuid: A_UUID,
			title: 'Anime A',
			name_eng: null,
			name_jap: null,
			media_count: 1,
			studios: ['Studio Alpha'],
			earliest_year: 2010,
			earliest_aired_from: '2010-04-01',
			rating_count: 0,
		},
		anime_b: {
			uuid: B_UUID,
			title: 'Anime B',
			name_eng: null,
			name_jap: null,
			media_count: 2,
			studios: ['Studio Beta'],
			earliest_year: 2018,
			earliest_aired_from: '2018-10-01',
			rating_count: 0,
		},
		pending_reclassifications: [],
		following_split: null,
	};
}

const member = (title: string, anime_uuid: string): FollowingSplitMember => ({
	media_uuid: `media-${title}`,
	title,
	name_eng: null,
	name_jap: null,
	anime_uuid,
});

describe('MergeCandidatesCard', () => {
	const originalFetch = globalThis.fetch;

	beforeEach(() => {
		globalThis.fetch = vi.fn(async () => jsonResponse([makeCandidate()])) as typeof fetch;
	});

	afterEach(() => {
		globalThis.fetch = originalFetch;
		vi.clearAllMocks();
	});

	async function renderWith(candidate: MergeCandidateListItem) {
		globalThis.fetch = vi.fn(async () => jsonResponse([candidate])) as typeof fetch;
		render(MergeCandidatesCard);
		await vi.waitFor(() => expect(screen.getByText('Anime A')).toBeInTheDocument());
	}

	it('shows the studios both sides share first, marked, ahead of more frequent ones', async () => {
		const candidate = makeCandidate();
		// Server order is most-frequent-first, so the shared studio arrives last on both
		// sides — only the shared-first rule brings it into the two that are shown.
		candidate.anime_a.studios = ['Studio Alpha', 'Studio Gamma', 'Shared Studio'];
		candidate.anime_b.studios = ['Studio Beta', 'Studio Delta', 'Shared Studio'];
		await renderWith(candidate);

		const shared = screen.getAllByText('Shared Studio');
		expect(shared).toHaveLength(2);
		for (const el of shared) expect(el).toHaveClass('text-primary');
		expect(screen.getByText('Studio Alpha')).not.toHaveClass('text-primary');
		expect(screen.queryByText('Studio Gamma')).not.toBeInTheDocument();
	});

	it('default merge POSTs the visible A side as keep_uuid', async () => {
		const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => {
			if (typeof url === 'string' && url.endsWith('/admin/merge-candidates')) {
				return jsonResponse([makeCandidate()]);
			}
			return jsonResponse({ surviving_anime_uuid: A_UUID });
		});
		globalThis.fetch = fetchMock as typeof fetch;

		render(MergeCandidatesCard);
		await vi.waitFor(() => expect(screen.getByText('Anime A')).toBeInTheDocument());
		const catalogueBaseline = get(catalogueChanged);

		await fireEvent.click(screen.getByRole('button', { name: /merge/i }));
		await fireEvent.click(screen.getByRole('button', { name: /confirm merge/i }));

		await vi.waitFor(() => {
			const mergeCall = fetchMock.mock.calls.find(([u]) => String(u).includes('/merge-candidates/merge?'));
			expect(mergeCall).toBeDefined();
			const body = JSON.parse((mergeCall![1] as RequestInit).body as string);
			expect(body.keep_uuid).toBe(A_UUID);
		});
		await vi.waitFor(() => expect(get(catalogueChanged)).toBe(catalogueBaseline + 1));
	});

	it('merges nothing on a double-click', async () => {
		const fetchMock = vi.fn(async (url: string, _init?: RequestInit) =>
			jsonResponse(String(url).endsWith('/admin/merge-candidates') ? [makeCandidate()] : {}),
		);
		globalThis.fetch = fetchMock as typeof fetch;
		render(MergeCandidatesCard);
		await vi.waitFor(() => expect(screen.getByText('Anime A')).toBeInTheDocument());

		await fireEvent.click(screen.getByRole('button', { name: /merge/i }), { detail: 1 });
		await fireEvent.click(screen.getByRole('button', { name: /confirm merge/i }), { detail: 2 });
		expect(fetchMock.mock.calls.some(([u]) => String(u).includes('/merge-candidates/merge?'))).toBe(false);
	});

	it('after Swap, merge POSTs the swapped side (anime_b) as keep_uuid', async () => {
		const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => {
			if (typeof url === 'string' && url.endsWith('/admin/merge-candidates')) {
				return jsonResponse([makeCandidate()]);
			}
			return jsonResponse({ surviving_anime_uuid: B_UUID });
		});
		globalThis.fetch = fetchMock as typeof fetch;

		render(MergeCandidatesCard);
		await vi.waitFor(() => expect(screen.getByText('Anime A')).toBeInTheDocument());

		await fireEvent.click(screen.getByRole('button', { name: /swap/i }));
		await fireEvent.click(screen.getByRole('button', { name: /^merge$/i }));
		await fireEvent.click(screen.getByRole('button', { name: /confirm merge/i }));

		await vi.waitFor(() => {
			const mergeCall = fetchMock.mock.calls.find(([u]) => String(u).includes('/merge-candidates/merge?'));
			expect(mergeCall).toBeDefined();
			const body = JSON.parse((mergeCall![1] as RequestInit).body as string);
			expect(body.keep_uuid).toBe(B_UUID);
		});
	});

	it('Refresh button does not collapse the list to a Loading state', async () => {
		let resolveSecondGet: ((value: Response) => void) | undefined;
		let getCallCount = 0;
		const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => {
			if (typeof url === 'string' && url.endsWith('/admin/merge-candidates')) {
				getCallCount += 1;
				if (getCallCount === 1) {
					return jsonResponse([makeCandidate()]);
				}
				// Hold the second GET open so we can observe the UI mid-fetch.
				return new Promise<Response>((resolve) => {
					resolveSecondGet = resolve;
				});
			}
			return jsonResponse({});
		});
		globalThis.fetch = fetchMock as typeof fetch;

		render(MergeCandidatesCard);
		await vi.waitFor(() => expect(screen.getByText('Anime A')).toBeInTheDocument());

		await fireEvent.click(screen.getByRole('button', { name: /refresh/i }));

		// Mid-refresh: the each-block must still render existing rows; the
		// Loading… branch must not have replaced them.
		expect(screen.getByText('Anime A')).toBeInTheDocument();
		expect(screen.queryByText(/loading…/i)).not.toBeInTheDocument();

		resolveSecondGet?.(jsonResponse([makeCandidate()]));
		await vi.waitFor(() => expect(getCallCount).toBe(2));
	});

	/** Each listed media of the opened split with its side, in order. */
	const splitRows = () => screen.getAllByRole('listitem').map((li) => li.textContent?.replace(/\s+/g, ' ').trim());

	it('names the coming split at the top, and lists its media with their sides once opened', async () => {
		const candidate = makeCandidate();
		candidate.anime_a.media_count = 16;
		candidate.following_split = {
			clusters: [[member('Film 1', A_UUID), member('Film 2', A_UUID)], [member('Spin-off 1', A_UUID), member('Spin-off 2', B_UUID)]],
			raised_if_kept: [A_UUID, B_UUID],
		};
		await renderWith(candidate);

		expect(screen.getByText('Split follows')).toBeInTheDocument();
		expect(screen.queryByText('Film 1')).not.toBeInTheDocument();

		await fireEvent.click(screen.getByRole('button', { name: 'A split will appear for 4 of 18 media' }));
		expect(screen.getByText('New anime 1')).toBeInTheDocument();
		expect(screen.getByText('New anime 2')).toBeInTheDocument();
		expect(splitRows()).toEqual(['Film 1 A', 'Film 2 A', 'Spin-off 1 A', 'Spin-off 2 B']);

		// The letters name the sides as the card shows them, so they follow Swap.
		await fireEvent.click(screen.getByRole('button', { name: /swap/i }));
		expect(splitRows()).toEqual(['Film 1 B', 'Film 2 B', 'Spin-off 1 B', 'Spin-off 2 A']);
	});

	it('shows the coming split only while a side that raises it is kept', async () => {
		const candidate = makeCandidate();
		candidate.following_split = { clusters: [[member('Spin-off 1', B_UUID), member('Spin-off 2', B_UUID)]], raised_if_kept: [B_UUID] };
		await renderWith(candidate);

		expect(screen.queryByText('Split follows')).not.toBeInTheDocument();
		expect(screen.queryByText(/a split will appear/i)).not.toBeInTheDocument();

		await fireEvent.click(screen.getByRole('button', { name: /swap/i }));
		expect(screen.getByText('Split follows')).toBeInTheDocument();
		await fireEvent.click(screen.getByText('A split will appear for 2 of 3 media'));
		// One new anime needs no number.
		expect(screen.queryByText('New anime 1')).not.toBeInTheDocument();
	});

	it('keeps a row busy when an earlier row\'s action finishes', async () => {
		const other = makeCandidate();
		other.uuid = 'dddddddd-dddd-dddd-dddd-dddddddddddd';
		let queue = [makeCandidate(), other];
		const answers: (() => void)[] = [];
		globalThis.fetch = vi.fn(async (url: string) =>
			String(url).endsWith('/admin/merge-candidates')
				? jsonResponse(queue)
				: new Promise<Response>((resolve) => answers.push(() => resolve(jsonResponse(undefined, 204)))),
		) as typeof fetch;
		render(MergeCandidatesCard);
		await vi.waitFor(() => expect(screen.getAllByText('Anime A')).toHaveLength(2));

		for (const expected of [1, 2]) {
			await fireEvent.click(screen.getAllByRole('button', { name: /^dismiss$/i })[0]);
			await fireEvent.click(screen.getByRole('button', { name: /confirm dismiss/i }));
			await vi.waitFor(() => expect(answers).toHaveLength(expected));
		}
		queue = [other];
		answers[0]();

		await vi.waitFor(() => expect(screen.getAllByText('Anime A')).toHaveLength(1));
		expect(screen.getByRole('button', { name: /dismissing/i })).toBeDisabled();
	});

	it('keeps the picked side when a reload brings the pair back in the other order', async () => {
		const candidate = makeCandidate();
		await renderWith(candidate);
		await fireEvent.click(screen.getByRole('button', { name: /swap/i }));

		// A split changed which side premiered first, so the backend now lists the picked one as A.
		const flipped = { ...candidate, anime_a: { ...candidate.anime_b, media_count: 9 }, anime_b: candidate.anime_a };
		globalThis.fetch = vi.fn(async () => jsonResponse([flipped])) as typeof fetch;
		bumpCurationRefresh();
		await vi.waitFor(() => expect(screen.getByText(/9 media/)).toBeInTheDocument());

		expect(screen.getByText(/A \(kept\)/).parentElement?.textContent).toContain('Anime B');
	});

	it('Swap reorders the visible A/B labels', async () => {
		render(MergeCandidatesCard);
		await vi.waitFor(() => expect(screen.getByText('Anime A')).toBeInTheDocument());

		// Pre-swap: card with 'A (kept)' label sits next to 'Anime A'.
		const aKeptBefore = screen.getByText(/A \(kept\)/);
		expect(aKeptBefore.parentElement?.textContent).toContain('Anime A');

		await fireEvent.click(screen.getByRole('button', { name: /swap/i }));

		// Post-swap: 'A (kept)' now sits next to 'Anime B'.
		const aKeptAfter = screen.getByText(/A \(kept\)/);
		expect(aKeptAfter.parentElement?.textContent).toContain('Anime B');
	});
});
