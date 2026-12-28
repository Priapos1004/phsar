import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/svelte';
import SplitCandidatesCard from '#lib/components/SplitCandidatesCard.svelte';
import { hangingFetch, jsonResponse } from './fixtures/response.ts';
import type { SplitCandidateListItem } from '#lib/types/api.ts';

vi.mock('#lib/stores/auth.ts', async () => {
	const { writable } = await import('svelte/store');
	return { token: writable('fake-token') };
});

const SOURCE_UUID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const CANDIDATE_UUID = 'cccccccc-cccc-cccc-cccc-cccccccccccc';

function makeCandidate(): SplitCandidateListItem {
	return {
		uuid: CANDIDATE_UUID,
		detected_by: 'scrape',
		created_at: '2026-05-09T10:00:00Z',
		dismissed_at: null,
		source_anime: {
			uuid: SOURCE_UUID,
			title: 'Bundled Source',
			name_eng: null,
			name_jap: null,
			media_count: 3,
			studios: ['Studio Alpha'],
			earliest_year: 2016,
			earliest_aired_from: '2016-04-01',
			rating_count: 0,
		},
		clusters: [
			{
				suggested_anchor_mal_id: 820021,
				substance_member_mal_ids: [820021, 820022],
				bridge_edges: [[820011, 820021, 'spin-off']],
				members: [
					{
						media_uuid: 'dddddddd-dddd-dddd-dddd-dddddddddddd',
						mal_id: 820021,
						title: 'Offshoot S1',
						name_eng: null,
						name_jap: null,
						media_type: 'tv',
						relation_type: 'side_story',
					},
					{
						media_uuid: 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee',
						mal_id: 820022,
						title: 'Offshoot S2',
						name_eng: null,
						name_jap: null,
						media_type: 'tv',
						relation_type: 'side_story',
					},
				],
			},
		],
	};
}

/** What the backend's queue holds; each list request answers with it as it is then. */
let queue: SplitCandidateListItem[];

/** Serves the pending list; `onAction` answers everything else.
 *  The dismissed list is not routed — DismissedDecisionsSection fetches it only
 *  on first expand, and no test here expands it. */
function routedFetch(onAction: (url: string) => Response | Promise<Response> = () => jsonResponse({})) {
	return vi.fn(async (url: string) => {
		const u = String(url);
		if (u.endsWith('/admin/split-candidates')) return jsonResponse(queue);
		return onAction(u);
	});
}

describe('SplitCandidatesCard', () => {
	const originalFetch = globalThis.fetch;
	let fetchMock: ReturnType<typeof routedFetch>;

	/** Installs a mock and renders; returns the mock so tests can read its calls. */
	function mount(onAction?: (url: string) => Response | Promise<Response>) {
		fetchMock = routedFetch(onAction);
		globalThis.fetch = fetchMock as unknown as typeof fetch;
		render(SplitCandidatesCard);
		return fetchMock;
	}

	const splitCalls = () => fetchMock.mock.calls.filter(([u]) => String(u).includes('/split-candidates/split?'));

	beforeEach(() => {
		queue = [makeCandidate()];
		globalThis.fetch = routedFetch() as unknown as typeof fetch;
	});

	afterEach(() => {
		globalThis.fetch = originalFetch;
		vi.clearAllMocks();
	});

	async function waitForCard() {
		await vi.waitFor(() => expect(screen.getByText('Bundled Source')).toBeInTheDocument());
	}

	it('renders the source anime and its cluster count', async () => {
		mount();
		await waitForCard();
		expect(screen.getByText('1 cluster')).toBeInTheDocument();
	});

	it('Split alone does not POST — only Confirm split does', async () => {
		mount(() => jsonResponse({ surviving_anime_uuid: SOURCE_UUID, new_anime_uuids: ['f1'] }));
		await waitForCard();

		// Splitting re-parents media and creates anime rows; the first click must
		// only arm the confirm step, never fire the request.
		await fireEvent.click(screen.getByRole('button', { name: /^split$/i }));
		expect(splitCalls()).toHaveLength(0);

		await fireEvent.click(screen.getByRole('button', { name: /confirm split/i }));
		await vi.waitFor(() => {
			expect(splitCalls()).toHaveLength(1);
			expect(String(splitCalls()[0][0])).toContain(CANDIDATE_UUID);
		});
	});

	it('Cancel disarms the confirm step without POSTing', async () => {
		mount();
		await waitForCard();

		await fireEvent.click(screen.getByRole('button', { name: /^split$/i }));
		await fireEvent.click(screen.getByRole('button', { name: /cancel/i }));

		expect(screen.queryByRole('button', { name: /confirm split/i })).not.toBeInTheDocument();
		expect(splitCalls()).toHaveLength(0);
	});

	it('Confirm dismiss drops the row at once', async () => {
		mount();
		await waitForCard();

		// The queue still lists it, and the reload hangs, so only the card itself can drop it.
		await fireEvent.click(screen.getByRole('button', { name: /^dismiss$/i }));
		globalThis.fetch = vi.fn(async (url: string, init?: RequestInit) =>
			String(url).endsWith('/admin/split-candidates') ? hangingFetch(url, init) : jsonResponse(undefined, 204),
		) as typeof fetch;
		await fireEvent.click(screen.getByRole('button', { name: /confirm dismiss/i }));

		await vi.waitFor(() => expect(screen.queryByText('Bundled Source')).not.toBeInTheDocument());
	});

	it('loads the newer split when an action elsewhere superseded the one on screen', async () => {
		const detail = 'Split candidate is already dismissed — cannot resolve again.';
		mount(() => {
			const newer = makeCandidate();
			newer.uuid = 'ffffffff-ffff-ffff-ffff-ffffffffffff';
			newer.source_anime.title = 'Source, one season later';
			queue = [newer];
			return jsonResponse({ detail }, 409);
		});
		await waitForCard();

		await fireEvent.click(screen.getByRole('button', { name: /^split$/i }));
		await fireEvent.click(screen.getByRole('button', { name: /confirm split/i }));

		await vi.waitFor(() => expect(screen.getByText('Source, one season later')).toBeInTheDocument());
		expect(screen.queryByText('Bundled Source')).not.toBeInTheDocument();
		expect(screen.getByText(detail)).toBeInTheDocument();
	});

	it('reports the split after its reload', async () => {
		mount(() => {
			queue = [];
			return jsonResponse({ surviving_anime_uuid: SOURCE_UUID, new_anime_uuids: ['f1'] });
		});
		await waitForCard();
		await fireEvent.click(screen.getByRole('button', { name: /^split$/i }));
		await fireEvent.click(screen.getByRole('button', { name: /confirm split/i }));

		await vi.waitFor(() => expect(screen.getByText('No pending split candidates.')).toBeInTheDocument());
		expect(screen.getByText('Split succeeded — 1 new anime row created.')).toBeInTheDocument();
	});

	it('cluster members stay collapsed until the summary is clicked', async () => {
		mount();
		await waitForCard();

		expect(screen.queryByText('Offshoot S1')).not.toBeInTheDocument();

		await fireEvent.click(screen.getByText(/2 media across 1 new anime row/));

		expect(screen.getByText('Offshoot S1')).toBeInTheDocument();
		expect(screen.getByText('Offshoot S2')).toBeInTheDocument();
	});

	it('Refresh does not collapse the list back to Loading', async () => {
		let resolveSecondGet: ((value: Response) => void) | undefined;
		let getCallCount = 0;
		const deferred = vi.fn(async (url: string) => {
			const u = String(url);
			if (u.endsWith('/admin/split-candidates')) {
				getCallCount += 1;
				if (getCallCount === 1) return jsonResponse([makeCandidate()]);
				// Hold the second GET open so the mid-fetch UI is observable.
				return new Promise<Response>((resolve) => {
					resolveSecondGet = resolve;
				});
			}
			return jsonResponse({});
		});
		globalThis.fetch = deferred as unknown as typeof fetch;

		render(SplitCandidatesCard);
		await vi.waitFor(() => expect(screen.getByText('Bundled Source')).toBeInTheDocument());

		await fireEvent.click(screen.getByRole('button', { name: /refresh/i }));
		await vi.waitFor(() => expect(getCallCount).toBe(2));

		// `loading` latches off after the first fetch; only `refreshing` toggles,
		// so existing rows must stay on screen while the second GET is in flight.
		expect(screen.getByText('Bundled Source')).toBeInTheDocument();
		expect(screen.queryByText(/loading…/i)).not.toBeInTheDocument();

		resolveSecondGet?.(jsonResponse([makeCandidate()]));
	});
});
