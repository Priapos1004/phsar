import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { get } from 'svelte/store';
import { render, screen, fireEvent } from '@testing-library/svelte';
import BackupsCard from '#lib/components/BackupsCard.svelte';
import type { AdminJobResponse, BackupMetadata, JobStatus } from '#lib/types/api.ts';
import { jsonResponse } from './fixtures/response.ts';
import { adminJob, adminJobsPage } from './fixtures/job.ts';

vi.mock('#lib/stores/auth.ts', async () => {
	const { writable } = await import('svelte/store');
	return { token: writable('fake-token') };
});

// The list endpoint returns an envelope: the live schema revision + the rows.
function backupList(rows: BackupMetadata[], dbRevision: string | null = null) {
	return { db_revision: dbRevision, backups: rows };
}

function makeBackup(overrides: Partial<BackupMetadata> = {}): BackupMetadata {
	return {
		filename: 'phsar-2026-05-09T10-00-00Z.dump',
		size_bytes: 1_048_576,
		created_at: '2026-05-09T10:00:00Z',
		integrity: 'ok',
		source: 'manual',
		content_hash: 'abc123',
		is_current: false,
		status: 'ok',
		...overrides,
	};
}

function makeJob(overrides: Partial<AdminJobResponse> = {}): AdminJobResponse {
	return adminJob({
		uuid: '44444444-4444-4444-4444-444444444444',
		kind: 'backup',
		status: 'running',
		...overrides,
	});
}

type FetchMock = ReturnType<typeof vi.fn>;

/** `/admin/jobs` answers with whatever `items()` returns at the time; the dump list is empty. */
function mockJobs(items: () => AdminJobResponse[] | Promise<AdminJobResponse[]>): FetchMock {
	const fetchMock = vi.fn(async (url: string) =>
		jsonResponse(String(url).includes('/admin/jobs') ? adminJobsPage(...(await items())) : backupList([])),
	);
	globalThis.fetch = fetchMock as typeof fetch;
	return fetchMock;
}

function posts(fetchMock: FetchMock) {
	return fetchMock.mock.calls.filter(
		([, init]) => (init as RequestInit | undefined)?.method?.toUpperCase() === 'POST',
	);
}

function jobPolls(fetchMock: FetchMock): number {
	return fetchMock.mock.calls.filter(([url]) => String(url).includes('/admin/jobs')).length;
}

function listFetches(fetchMock: FetchMock): number {
	return fetchMock.mock.calls.filter(([url]) => String(url).endsWith('/admin/backups')).length;
}

const spinner = () => screen.queryByLabelText('Backup in progress');

describe('BackupsCard', () => {
	const originalFetch = globalThis.fetch;

	beforeEach(async () => {
		const { optimisticJobs } = await import('#lib/stores/jobs.ts');
		optimisticJobs.set([]);
		// Reset the shared global toast slot — BackupsCard now fires its
		// "queued" toast through push() rather than a local <Toast>.
		const { activeToast } = await import('#lib/stores/toast.ts');
		activeToast.set(null);
	});

	afterEach(() => {
		globalThis.fetch = originalFetch;
		vi.useRealTimers();
		vi.clearAllMocks();
	});

	it('clicking Create backup enqueues and shows the queued toast', async () => {
		const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
			const method = (init?.method ?? 'GET').toUpperCase();
			if (String(url).endsWith('/admin/backups') && method === 'POST') {
				return jsonResponse({ job_uuid: '11111111-1111-1111-1111-111111111111' }, 202);
			}
			if (String(url).endsWith('/admin/backups')) {
				return jsonResponse(backupList([makeBackup()]));
			}
			return jsonResponse({});
		});
		globalThis.fetch = fetchMock as typeof fetch;

		const { optimisticJobs } = await import('#lib/stores/jobs.ts');
		const { activeToast } = await import('#lib/stores/toast.ts');

		render(BackupsCard);
		await vi.waitFor(() => expect(screen.getByText('Create backup')).toBeInTheDocument());

		await fireEvent.click(screen.getByText('Create backup'));

		// The toast is now global (pushToast → activeToast store, rendered by
		// the layout's ToastHost which isn't mounted here), so assert the store.
		await vi.waitFor(() => {
			expect(get(activeToast)?.message).toBe(
				"Backup queued. We'll let you know when it's ready.",
			);
		});

		const postCalls = posts(fetchMock);
		expect(postCalls).toHaveLength(1);
		expect(String(postCalls[0][0])).toMatch(/\/admin\/backups$/);

		const seeded = get(optimisticJobs);
		expect(seeded).toHaveLength(1);
		expect(seeded[0]).toMatchObject({
			uuid: '11111111-1111-1111-1111-111111111111',
			kind: 'backup',
			status: 'queued',
		});
	});

	it('holds Create off while the backup it queued is pending, nudging the bell once', async () => {
		let queued = false;
		const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
			const method = (init?.method ?? 'GET').toUpperCase();
			if (String(url).endsWith('/admin/backups') && method === 'POST') {
				queued = true;
				return jsonResponse({ job_uuid: '22222222-2222-2222-2222-222222222222' }, 202);
			}
			if (String(url).includes('/admin/jobs')) {
				return jsonResponse(queued ? adminJobsPage(makeJob({ status: 'queued' })) : adminJobsPage());
			}
			return jsonResponse(backupList([]));
		});
		globalThis.fetch = fetchMock as typeof fetch;
		const { jobsRefresh } = await import('#lib/stores/jobs.ts');
		const baseline = get(jobsRefresh);

		render(BackupsCard);
		const button = await vi.waitFor(() => screen.getByRole('button', { name: /Create backup/ }));

		await fireEvent.click(button);
		await fireEvent.click(button);
		await vi.waitFor(() => expect(spinner()).toBeInTheDocument());
		// Once the request's own guard has lifted, only the pending backup holds
		// Create off. Asserted on the attribute: jsdom runs a disabled button's
		// click handler, which a browser never does.
		await new Promise((resolve) => setTimeout(resolve, 0));
		expect(button).toBeDisabled();

		expect(posts(fetchMock)).toHaveLength(1);
		// Without the nudge the bell would wait out its idle poll to show the
		// queued row; a second one would cost the bell a duplicate fetch.
		expect(get(jobsRefresh)).toBe(baseline + 1);
	});

	it('shows a running backup, polls it each second, and refetches the list when it ends', async () => {
		vi.useFakeTimers();
		let status: JobStatus = 'running';
		const fetchMock = mockJobs(() => [makeJob({ status, stage: 'Dumping' })]);

		// A backup already running when the page loads, enqueued from anywhere.
		const { bumpBackupSaved, jobsRefresh } = await import('#lib/stores/jobs.ts');
		const bellNudges = get(jobsRefresh);
		render(BackupsCard);
		await vi.advanceTimersByTimeAsync(0);
		expect(spinner()).toBeInTheDocument();
		expect(screen.getByRole('button', { name: /Create backup/ })).toBeDisabled();
		const listFetchesWhileRunning = listFetches(fetchMock);
		// Seeing the backup nudges the bell; an unchanged tick does not.
		expect(get(jobsRefresh)).toBe(bellNudges + 1);

		await vi.advanceTimersByTimeAsync(1000);
		expect(jobPolls(fetchMock)).toBe(2);
		expect(get(jobsRefresh)).toBe(bellNudges + 1);

		status = 'succeeded';
		await vi.advanceTimersByTimeAsync(1000);
		expect(spinner()).not.toBeInTheDocument();
		expect(screen.getByRole('button', { name: /Create backup/ })).toBeEnabled();
		expect(listFetches(fetchMock)).toBe(listFetchesWhileRunning + 1);
		// …and so does seeing it end, so the bell marks it done in the same moment.
		expect(get(jobsRefresh)).toBe(bellNudges + 2);

		// The bell then reports the same backup saved: nothing new to fetch.
		bumpBackupSaved();
		await vi.advanceTimersByTimeAsync(0);
		expect(listFetches(fetchMock)).toBe(listFetchesWhileRunning + 1);

		// Idle again: back to the slow poll.
		await vi.advanceTimersByTimeAsync(5000);
		expect(jobPolls(fetchMock)).toBe(4);
	});

	it('reloads the list for a backup that started and ended between two idle checks', async () => {
		vi.useFakeTimers();
		let items: AdminJobResponse[] = [];
		const fetchMock = mockJobs(() => items);

		render(BackupsCard);
		await vi.advanceTimersByTimeAsync(0);
		const listFetchesBefore = listFetches(fetchMock);

		// The nightly backup, a few seconds long, came and went unseen.
		items = [makeJob({ status: 'succeeded' })];
		await vi.advanceTimersByTimeAsync(30_000);
		expect(spinner()).not.toBeInTheDocument();
		expect(listFetches(fetchMock)).toBe(listFetchesBefore + 1);
	});

	it('ignores an older check that answers after a newer one, and polls on', async () => {
		vi.useFakeTimers();
		const running = makeJob({ stage: 'Dumping' });
		const answers: ((items: AdminJobResponse[]) => void)[] = [];
		const fetchMock = mockJobs(() =>
			jobPolls(fetchMock) === 1 ? [running] : new Promise<AdminJobResponse[]>((resolve) => answers.push(resolve)),
		);
		const { bumpBackupSaved } = await import('#lib/stores/jobs.ts');

		render(BackupsCard);
		await vi.advanceTimersByTimeAsync(0);
		expect(spinner()).toBeInTheDocument();

		await vi.advanceTimersByTimeAsync(1000); // the poll's check, left hanging
		bumpBackupSaved(); // a newer check, from the bell
		await vi.advanceTimersByTimeAsync(0);
		expect(answers).toHaveLength(2);

		answers[1]([makeJob({ status: 'succeeded' })]);
		await vi.advanceTimersByTimeAsync(0);
		expect(spinner()).not.toBeInTheDocument();
		answers[0]([running]);
		await vi.advanceTimersByTimeAsync(0);
		expect(spinner()).not.toBeInTheDocument();
		// The older answer landing last must not hold the poll shut.
		const polls = jobPolls(fetchMock);
		await vi.advanceTimersByTimeAsync(30_000);
		expect(jobPolls(fetchMock)).toBe(polls + 1);
	});

	it('polls on after a check fails', async () => {
		vi.useFakeTimers();
		let fail = false;
		const fetchMock = mockJobs(() => {
			if (fail) throw new Error('down');
			return [makeJob({ stage: 'Dumping' })];
		});

		render(BackupsCard);
		await vi.advanceTimersByTimeAsync(0);
		fail = true;
		await vi.advanceTimersByTimeAsync(1000); // this tick's check fails
		fail = false;
		await vi.advanceTimersByTimeAsync(1000);
		expect(jobPolls(fetchMock)).toBe(3);
		expect(spinner()).toBeInTheDocument();
	});

	it('keeps up while every check takes longer than the poll', async () => {
		vi.useFakeTimers();
		let status: JobStatus = 'running';
		// After the mount's, each check answers in 1.5 s, as from a backend busy with the dump.
		const fetchMock = mockJobs(async () => {
			if (jobPolls(fetchMock) > 1) await new Promise((resolve) => setTimeout(resolve, 1500));
			return [makeJob({ status, stage: 'Dumping' })];
		});

		render(BackupsCard);
		await vi.advanceTimersByTimeAsync(0);
		expect(spinner()).toBeInTheDocument();

		status = 'succeeded';
		// The check sent at 1 s answers at 2.5 s; the 2 s tick skipped while it was out.
		await vi.advanceTimersByTimeAsync(2500);
		expect(jobPolls(fetchMock)).toBe(2);
		expect(spinner()).not.toBeInTheDocument();
	});

	it('polls again once a later check answers, past one that never does', async () => {
		vi.useFakeTimers();
		let hang = false;
		const fetchMock = mockJobs(async () => {
			if (hang) await new Promise(() => {});
			return [makeJob({ stage: 'Dumping' })];
		});
		const { bumpBackupSaved } = await import('#lib/stores/jobs.ts');

		render(BackupsCard);
		await vi.advanceTimersByTimeAsync(0);
		hang = true;
		await vi.advanceTimersByTimeAsync(1000); // this tick's check never answers
		hang = false;
		bumpBackupSaved(); // the bell's nudge sends one that does
		await vi.advanceTimersByTimeAsync(0);
		const polls = jobPolls(fetchMock);
		await vi.advanceTimersByTimeAsync(1000);
		expect(jobPolls(fetchMock)).toBe(polls + 1);
	});

	it('fetches nothing extra when the admin flicks away and back while idle', async () => {
		vi.useFakeTimers();
		const fetchMock = mockJobs(() => []);

		const { rerender } = render(BackupsCard, { props: { visible: true } });
		await vi.advanceTimersByTimeAsync(0);
		await rerender({ visible: false });
		await vi.advanceTimersByTimeAsync(2000);
		await rerender({ visible: true });
		await vi.advanceTimersByTimeAsync(0);
		expect(jobPolls(fetchMock)).toBe(1);
	});

	it('picks up a backup started elsewhere on its idle poll', async () => {
		vi.useFakeTimers();
		let items: AdminJobResponse[] = [];
		const fetchMock = mockJobs(() => items);

		render(BackupsCard);
		await vi.advanceTimersByTimeAsync(0);
		expect(jobPolls(fetchMock)).toBe(1);

		// The nightly backup: a system job, so nothing on this page enqueued it.
		items = [makeJob({ stage: 'Dumping' })];
		await vi.advanceTimersByTimeAsync(29_000);
		expect(spinner()).not.toBeInTheDocument();
		await vi.advanceTimersByTimeAsync(1000);
		expect(spinner()).toBeInTheDocument();
	});

	it('stops polling while its tab is hidden, and checks again on return', async () => {
		vi.useFakeTimers();
		const fetchMock = mockJobs(() => [makeJob({ stage: 'Dumping' })]);

		const { rerender } = render(BackupsCard, { props: { visible: true } });
		await vi.advanceTimersByTimeAsync(0);
		expect(jobPolls(fetchMock)).toBe(1);

		await rerender({ visible: false });
		await vi.advanceTimersByTimeAsync(5000);
		expect(jobPolls(fetchMock)).toBe(1);

		await rerender({ visible: true });
		await vi.advanceTimersByTimeAsync(0);
		expect(jobPolls(fetchMock)).toBe(2);
		await vi.advanceTimersByTimeAsync(1000);
		expect(jobPolls(fetchMock)).toBe(3);
	});

	it('pins the is_current row to the top of the newest-first sort even when older', async () => {
		// Scenario: admin restored to an older dump. Newest-first sort would
		// normally put the older Current row below the newer non-Current ones,
		// hiding "what's actually live" below the fold. We pin Current to the
		// top of the default sort to keep it salient.
		const older = makeBackup({
			filename: 'phsar-2026-05-01T00-00-00Z.dump',
			created_at: '2026-05-01T00:00:00Z',
			source: 'cron',
			is_current: true,
		});
		const middle = makeBackup({
			filename: 'phsar-2026-05-05T00-00-00Z.dump',
			created_at: '2026-05-05T00:00:00Z',
			source: 'cron',
			is_current: false,
		});
		const newest = makeBackup({
			filename: 'phsar-2026-05-09T00-00-00Z.dump',
			created_at: '2026-05-09T00:00:00Z',
			source: 'cron',
			is_current: false,
		});

		globalThis.fetch = vi.fn(async () =>
			jsonResponse(backupList([newest, middle, older])),
		) as typeof fetch;

		render(BackupsCard);

		// Wait for the list to render. The order of `<code>` elements in the
		// DOM mirrors the visual top-to-bottom order of dump rows.
		await vi.waitFor(() => {
			expect(screen.getByText(older.filename)).toBeInTheDocument();
		});
		const filenames = screen
			.getAllByText(/phsar-.*\.dump/)
			.map((el) => el.textContent);
		expect(filenames).toEqual([
			older.filename, // pinned because is_current
			newest.filename, // then the rest in newest-first order
			middle.filename,
		]);
	});

	it('does not reorder when no row has is_current', async () => {
		// Sanity check: without an is_current row, newest-first behaves
		// exactly as before (the pin logic is a no-op).
		const older = makeBackup({
			filename: 'phsar-2026-05-01T00-00-00Z.dump',
			created_at: '2026-05-01T00:00:00Z',
		});
		const newest = makeBackup({
			filename: 'phsar-2026-05-09T00-00-00Z.dump',
			created_at: '2026-05-09T00:00:00Z',
		});

		globalThis.fetch = vi.fn(async () =>
			jsonResponse(backupList([newest, older])),
		) as typeof fetch;

		render(BackupsCard);
		await vi.waitFor(() => {
			expect(screen.getByText(older.filename)).toBeInTheDocument();
		});
		const filenames = screen
			.getAllByText(/phsar-.*\.dump/)
			.map((el) => el.textContent);
		expect(filenames).toEqual([newest.filename, older.filename]);
	});

	// "ok" claims restorable-right-now, so it needs an intact file AND the live
	// schema. These pin the three-way outcome — a legacy dump with no recorded
	// revision must not be accused of being stale.
	async function renderWithBackups(rows: BackupMetadata[], dbRevision: string | null = null) {
		globalThis.fetch = vi.fn(async (url: string) =>
			String(url).endsWith('/admin/backups')
				? jsonResponse(backupList(rows, dbRevision))
				: jsonResponse({}),
		) as unknown as typeof fetch;
		render(BackupsCard);
		await vi.waitFor(() => expect(screen.getByText(rows[0].filename)).toBeInTheDocument());
	}

	it('shows "ok" for an intact dump on the live schema', async () => {
		await renderWithBackups(
			[makeBackup({ alembic_revision: 'd9e4a1c7b3f2', schema_current: true, status: 'ok' })],
			'd9e4a1c7b3f2',
		);
		expect(screen.getByText('ok')).toBeInTheDocument();
		expect(screen.queryByText('schema outdated')).not.toBeInTheDocument();
		// Twice: once on the row (beside its size) and once as the header's
		// live-schema reference, which now comes from the response envelope.
		expect(screen.getAllByText('d9e4a1c7')).toHaveLength(2);
	});

	it('shows the live schema as unknown when the server could not read it', async () => {
		// `db_revision: null` means read_db_revision() failed — a property of the
		// SERVER, not of the dumps. Scoped to the controls row because a dump with
		// no verdict renders its own `unknown` badge too.
		await renderWithBackups(
			[makeBackup({ alembic_revision: 'd9e4a1c7b3f2', schema_current: null, status: 'unknown' })],
			null,
		);
		expect(screen.getByTestId('live-db-revision')).toHaveTextContent('unknown');
	});

	it('replaces "ok" with "schema outdated" on a revision mismatch', async () => {
		await renderWithBackups(
			[makeBackup({ alembic_revision: 'b7f3a1c9d2e5', schema_current: false, status: 'outdated' })],
			'd9e4a1c7b3f2',
		);
		expect(screen.getByText('schema outdated')).toBeInTheDocument();
		expect(screen.queryByText('ok')).not.toBeInTheDocument();
	});

	it('does NOT show "ok" for a dump with no recorded revision', async () => {
		// The server composes `unknown` for a revision-less dump precisely so it is
		// never advertised as restorable. Fixtures here must stay states the server can
		// actually emit: `status: 'ok'` with `schema_current: null` is impossible, and
		// asserting on it would pass while the card composed its own verdict.
		await renderWithBackups(
			[makeBackup({ alembic_revision: null, schema_current: null, status: 'unknown' })],
			'd9e4a1c7b3f2',
		);
		expect(screen.queryByText('ok')).not.toBeInTheDocument();
		expect(screen.queryByText('schema outdated')).not.toBeInTheDocument();
	});

	it('drops the spinner as soon as the bell reports the backup saved', async () => {
		vi.useFakeTimers();
		let status: JobStatus = 'running';
		const fetchMock = mockJobs(() => [makeJob({ status, stage: 'Applying retention' })]);

		render(BackupsCard);
		await vi.advanceTimersByTimeAsync(0);
		expect(spinner()).toBeInTheDocument();
		const listFetchesBefore = listFetches(fetchMock);

		// Between this card's polls, the bell sees the backup succeed.
		status = 'succeeded';
		const { bumpBackupSaved } = await import('#lib/stores/jobs.ts');
		bumpBackupSaved();
		await vi.advanceTimersByTimeAsync(0);
		expect(spinner()).not.toBeInTheDocument();
		expect(listFetches(fetchMock)).toBe(listFetchesBefore + 1);
	});

	it('reloads the list for a backup the bell saw end before the tab was first shown', async () => {
		vi.useFakeTimers();
		let items: AdminJobResponse[] = [];
		const fetchMock = mockJobs(() => items);

		render(BackupsCard, { props: { visible: false } });
		await vi.advanceTimersByTimeAsync(0);
		const listFetchesBefore = listFetches(fetchMock);

		// A retry from the bell, while the admin is on another tab.
		items = [makeJob({ status: 'succeeded' })];
		const { bumpBackupSaved } = await import('#lib/stores/jobs.ts');
		bumpBackupSaved();
		await vi.advanceTimersByTimeAsync(0);
		expect(listFetches(fetchMock)).toBe(listFetchesBefore + 1);
	});
});
