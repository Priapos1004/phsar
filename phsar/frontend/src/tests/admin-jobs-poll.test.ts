import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/svelte';
import AdminJobsLogTab from '#lib/components/admin/AdminJobsLogTab.svelte';
import { api, ApiError } from '#lib/api.ts';
import { clearJobsFilter, jobsFilter } from '#lib/stores/adminJobsFilter.ts';
import type { AdminJobsPage } from '#lib/types/api.ts';
import { adminJob, adminJobsPage } from './fixtures/job.ts';
import { POLL_MS } from '#lib/utils/poll.svelte.ts';

vi.mock('#lib/api.ts', () => ({
	api: { get: vi.fn() },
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

/** Every load from here on waits until the test answers it, in any order. */
function holdLoads(): ((page: AdminJobsPage) => void)[] {
	const answers: ((page: AdminJobsPage) => void)[] = [];
	vi.mocked(api.get).mockImplementation(
		() => new Promise((resolve) => answers.push(resolve)) as ReturnType<typeof api.get>,
	);
	return answers;
}

/** Let the pending load() settle before asserting on call counts. */
async function settle() {
	await vi.advanceTimersByTimeAsync(0);
}

describe('AdminJobsLogTab poll gating', () => {
	beforeEach(() => {
		clearJobsFilter();
		vi.mocked(api.get).mockResolvedValue(adminJobsPage());
		vi.useFakeTimers();
	});

	afterEach(() => {
		vi.useRealTimers();
		vi.clearAllMocks();
	});

	it('still loads once on mount while hidden, so a tab switch is instant', async () => {
		render(AdminJobsLogTab, { props: { visible: false } });
		await settle();
		expect(api.get).toHaveBeenCalledTimes(1);
	});

	it('does not poll while hidden', async () => {
		render(AdminJobsLogTab, { props: { visible: false } });
		await settle();
		vi.mocked(api.get).mockClear();

		// Four idle intervals' worth of time: an ungated poll would have fired.
		await vi.advanceTimersByTimeAsync(POLL_MS.idle * 4);
		expect(api.get).not.toHaveBeenCalled();
	});

	it('polls on the idle interval while visible', async () => {
		render(AdminJobsLogTab, { props: { visible: true } });
		await settle();
		vi.mocked(api.get).mockClear();

		await vi.advanceTimersByTimeAsync(POLL_MS.idle);
		expect(api.get).toHaveBeenCalledTimes(1);
	});

	it('does not double-fetch on mount when already visible', async () => {
		render(AdminJobsLogTab, { props: { visible: true } });
		await settle();
		// The filter effect owns the first load; the poll effect must not add
		// its catch-up fetch on top of it.
		expect(api.get).toHaveBeenCalledTimes(1);
	});

	it('catches up on re-show once a poll tick has been missed', async () => {
		const { rerender } = render(AdminJobsLogTab, { props: { visible: false } });
		await settle();
		await vi.advanceTimersByTimeAsync(POLL_MS.idle);
		vi.mocked(api.get).mockClear();

		await rerender({ visible: true });
		await settle();
		expect(api.get).toHaveBeenCalledTimes(1);
	});

	it('does not catch up on a detour shorter than one tick', async () => {
		// Flicking through tabs must not fetch on every return — that would
		// cost more than the ungated poll this gating replaced.
		const { rerender } = render(AdminJobsLogTab, { props: { visible: true } });
		await settle();
		vi.mocked(api.get).mockClear();

		await rerender({ visible: false });
		await vi.advanceTimersByTimeAsync(1000);
		await rerender({ visible: true });
		await settle();
		expect(api.get).not.toHaveBeenCalled();
	});

	it('stops polling again when the tab is hidden', async () => {
		const { rerender } = render(AdminJobsLogTab, { props: { visible: true } });
		await settle();

		await rerender({ visible: false });
		await settle();
		vi.mocked(api.get).mockClear();

		await vi.advanceTimersByTimeAsync(POLL_MS.idle * 4);
		expect(api.get).not.toHaveBeenCalled();
	});

	it('polls one load at a time while every load outlasts the poll', async () => {
		const running = adminJob({ status: 'running' });
		vi.mocked(api.get).mockResolvedValueOnce(adminJobsPage(running));
		render(AdminJobsLogTab, { props: { visible: true } });
		await settle();
		expect(screen.getByText('running')).toBeInTheDocument();

		// The first tick's load is still out five ticks later, and none goes out beside it.
		const answers = holdLoads();
		await vi.advanceTimersByTimeAsync(POLL_MS.active * 6);
		expect(answers).toHaveLength(1);
		answers[0](adminJobsPage({ ...running, status: 'succeeded' }));
		await settle();
		expect(screen.getByText('succeeded')).toBeInTheDocument();
		// Once that load settles, the poll goes on.
		await vi.advanceTimersByTimeAsync(POLL_MS.idle);
		expect(answers).toHaveLength(2);
	});

	it('skips a tick while a filter load is out, and polls on once it answers', async () => {
		render(AdminJobsLogTab, { props: { visible: true } });
		await settle();

		const answers = holdLoads();
		jobsFilter.update((f) => ({ ...f, status: 'failed' }));
		await vi.advanceTimersByTimeAsync(POLL_MS.idle);
		expect(answers).toHaveLength(1);

		answers[0](adminJobsPage(adminJob({ status: 'failed' })));
		await settle();
		expect(screen.getByText('failed')).toBeInTheDocument();
		await vi.advanceTimersByTimeAsync(POLL_MS.idle);
		expect(answers).toHaveLength(2);
	});

	it('keeps the idle pace when only an expanded child is running', async () => {
		// The sweep finished; one child was still running when its children loaded, and
		// children are never refreshed, so it must not hold the fast pace.
		vi.mocked(api.get).mockImplementation(async (_path, options) =>
			options?.params && 'parent_uuid' in options.params
				? adminJobsPage(adminJob({ status: 'running', kind: 'user_scrape' }))
				: adminJobsPage(adminJob({ status: 'succeeded', kind: 'seasonal_sweep' })),
		);
		render(AdminJobsLogTab, { props: { visible: true } });
		await settle();
		await fireEvent.click(screen.getByLabelText('Expand children'));
		await settle();
		expect(screen.getByText('running')).toBeInTheDocument();
		vi.mocked(api.get).mockClear();

		await vi.advanceTimersByTimeAsync(POLL_MS.idle - 1);
		expect(api.get).not.toHaveBeenCalled();
	});

	it('drops the error banner once a poll loads rows', async () => {
		vi.mocked(api.get).mockRejectedValueOnce(new ApiError(500, 'Jobs failed to load'));
		render(AdminJobsLogTab, { props: { visible: true } });
		await settle();
		expect(screen.getByText('Jobs failed to load')).toBeInTheDocument();

		vi.mocked(api.get).mockResolvedValue(adminJobsPage(adminJob({ status: 'succeeded' })));
		await vi.advanceTimersByTimeAsync(POLL_MS.idle);
		expect(screen.queryByText('Jobs failed to load')).not.toBeInTheDocument();
		expect(screen.getByText('succeeded')).toBeInTheDocument();
	});

	it('drops an answer for a filter since left, and polls on', async () => {
		render(AdminJobsLogTab, { props: { visible: true } });
		await settle();

		// The idle poll's load is still out when the admin filters to failed jobs.
		const answers = holdLoads();
		await vi.advanceTimersByTimeAsync(POLL_MS.idle);
		jobsFilter.update((f) => ({ ...f, status: 'failed' }));
		await settle();
		expect(answers).toHaveLength(2);

		answers[1](adminJobsPage(adminJob({ status: 'failed' })));
		await settle();
		answers[0](adminJobsPage(adminJob({ status: 'running' }))); // the left filter's, landing last
		await settle();
		expect(screen.queryByText('running')).not.toBeInTheDocument();
		expect(screen.getByText('failed')).toBeInTheDocument();
		// …nor hold the poll shut.
		await vi.advanceTimersByTimeAsync(POLL_MS.idle);
		expect(answers).toHaveLength(3);
	});
});
