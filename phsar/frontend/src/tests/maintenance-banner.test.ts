import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen } from '@testing-library/svelte';
import { get } from 'svelte/store';
import MaintenanceBanner from '#lib/components/MaintenanceBanner.svelte';
import { catalogueChanged, onBump } from '#lib/stores/jobs.ts';
import { serverUnreachable } from '#lib/stores/connection.ts';
import { bumpMaintenanceRefresh } from '#lib/stores/maintenance.ts';
import { POLL_MS } from '#lib/utils/poll.svelte.ts';
import { jsonResponse } from './fixtures/response.ts';

describe('MaintenanceBanner', () => {
	const originalFetch = globalThis.fetch;

	beforeEach(() => {
		vi.useFakeTimers();
		serverUnreachable.set(false);
	});

	afterEach(() => {
		globalThis.fetch = originalFetch;
		vi.useRealTimers();
	});

	function mockStatus(active: boolean, scheduledAt: string | null) {
		globalThis.fetch = vi.fn().mockResolvedValue({
			ok: true,
			status: 200,
			json: () => Promise.resolve({ active, scheduled_at: scheduledAt }),
		});
	}

	it('renders nothing when there is no scheduled or active window', async () => {
		mockStatus(false, null);
		const { container } = render(MaintenanceBanner);
		await vi.waitFor(() => {
			expect(globalThis.fetch).toHaveBeenCalled();
		});
		expect(container.querySelector('[role="status"]')).toBeNull();
	});

	it('shows a countdown when a maintenance window is scheduled within 30 min', async () => {
		const inFifteenMinutes = new Date(Date.now() + 15 * 60_000).toISOString();
		mockStatus(false, inFifteenMinutes);

		render(MaintenanceBanner);
		await vi.waitFor(() => {
			expect(screen.getByRole('status')).toBeInTheDocument();
		});
		// Allow ±1 min slop for fake-timer / Math.round boundary.
		expect(screen.getByRole('status')).toHaveTextContent(/starts in ~(14|15|16) minutes/);
	});

	it('hides the countdown when the schedule is more than 30 min out', async () => {
		const inAnHour = new Date(Date.now() + 60 * 60_000).toISOString();
		mockStatus(false, inAnHour);

		const { container } = render(MaintenanceBanner);
		await vi.waitFor(() => {
			expect(globalThis.fetch).toHaveBeenCalled();
		});
		expect(container.querySelector('[role="status"]')).toBeNull();
	});

	it('shows the in-progress message when active flag is set', async () => {
		mockStatus(true, null);

		render(MaintenanceBanner);
		await vi.waitFor(() => {
			expect(screen.getByRole('status')).toBeInTheDocument();
		});
		expect(screen.getByRole('status')).toHaveTextContent(/Maintenance in progress/);
	});

	it('signals a catalogue change once when a window it saw closes', async () => {
		const ended = vi.fn();
		const unsubscribe = onBump(catalogueChanged, ended);
		mockStatus(true, null);
		render(MaintenanceBanner);
		await vi.waitFor(() => expect(screen.getByRole('status')).toBeInTheDocument());
		expect(ended).not.toHaveBeenCalled();

		mockStatus(false, null);
		await vi.advanceTimersByTimeAsync(POLL_MS.maintenance);
		await vi.advanceTimersByTimeAsync(POLL_MS.maintenance);
		expect(ended).toHaveBeenCalledTimes(1);
		unsubscribe();
	});

	it('sends one status check at a time, folding refreshes into one check after it', async () => {
		const status = { active: false, scheduled_at: null };
		let answerFirst!: () => void;
		const fetchMock = vi
			.fn()
			.mockImplementationOnce(
				() => new Promise((resolve) => (answerFirst = () => resolve(jsonResponse(status)))),
			)
			.mockResolvedValue(jsonResponse(status));
		globalThis.fetch = fetchMock;
		render(MaintenanceBanner);
		await vi.advanceTimersByTimeAsync(0);
		expect(fetchMock).toHaveBeenCalledTimes(1);

		bumpMaintenanceRefresh();
		bumpMaintenanceRefresh();
		await vi.advanceTimersByTimeAsync(1000);
		expect(fetchMock).toHaveBeenCalledTimes(1);

		// Answered long before the next regular check is due: only the bumps send one now.
		answerFirst();
		await vi.advanceTimersByTimeAsync(0);
		expect(fetchMock).toHaveBeenCalledTimes(2);
		await vi.advanceTimersByTimeAsync(POLL_MS.maintenance - 1);
		expect(fetchMock).toHaveBeenCalledTimes(2);
	});

	it("checks at the reconnect pace while the server can't be reached, and at its own once it answers", async () => {
		const fetchMock = vi
			.fn()
			.mockRejectedValueOnce(new TypeError('Failed to fetch'))
			.mockResolvedValue(jsonResponse({ active: false, scheduled_at: null }));
		globalThis.fetch = fetchMock;
		render(MaintenanceBanner);
		await vi.advanceTimersByTimeAsync(0);
		expect(fetchMock).toHaveBeenCalledTimes(1);
		expect(get(serverUnreachable)).toBe(true);

		await vi.advanceTimersByTimeAsync(POLL_MS.reconnect);
		expect(fetchMock).toHaveBeenCalledTimes(2);
		expect(get(serverUnreachable)).toBe(false);

		await vi.advanceTimersByTimeAsync(POLL_MS.reconnect);
		expect(fetchMock).toHaveBeenCalledTimes(2);
		await vi.advanceTimersByTimeAsync(POLL_MS.maintenance - POLL_MS.reconnect);
		expect(fetchMock).toHaveBeenCalledTimes(3);
	});

	it('checks at once when another request finds the server unreachable', async () => {
		const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ active: false, scheduled_at: null }));
		globalThis.fetch = fetchMock;
		render(MaintenanceBanner);
		await vi.advanceTimersByTimeAsync(POLL_MS.reconnect + 1000);
		expect(fetchMock).toHaveBeenCalledTimes(1);

		serverUnreachable.set(true);
		// Within a few ms, not at the 30 s check: an overdue timer re-armed during an advance lands 1 ms late.
		await vi.advanceTimersByTimeAsync(10);
		expect(fetchMock).toHaveBeenCalledTimes(2);
	});

	it('uses singular "minute" for the 1-minute case', async () => {
		const inOneMinute = new Date(Date.now() + 60_000).toISOString();
		mockStatus(false, inOneMinute);

		render(MaintenanceBanner);
		await vi.waitFor(() => {
			expect(screen.getByRole('status')).toBeInTheDocument();
		});
		expect(screen.getByRole('status')).toHaveTextContent(/starts in ~1 minute(?!s)/);
	});
});
