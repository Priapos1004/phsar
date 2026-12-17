import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { flushSync } from 'svelte';
import { poll, RUN_LIMIT_MS, type Poll } from '#lib/utils/poll.svelte.ts';
import { READ_TIMEOUT_MS } from '#lib/api.ts';
import { track } from './fixtures/promise.ts';
import { restorePageVisibility, stubPageVisibility } from './fixtures/visibility.ts';

const DELAY = 1000;

/** Runs that settle only when the test says so. */
function heldRuns() {
	const calls: { signal: AbortSignal; resolve: () => void; reject: (err: unknown) => void }[] = [];
	const run = vi.fn(
		(signal: AbortSignal) =>
			new Promise<void>((resolve, reject) => calls.push({ signal, resolve, reject })),
	);
	return { run, calls };
}

describe('poll', () => {
	const inputs = $state({ delay: DELAY, enabled: true });
	let teardown: (() => void) | null = null;
	let setHidden: (value: boolean) => void;

	function start(run: (signal: AbortSignal) => Promise<unknown>): Poll {
		let p!: Poll;
		teardown = $effect.root(() => {
			p = poll(run, { delay: () => inputs.delay, enabled: () => inputs.enabled });
		});
		flushSync();
		return p;
	}

	beforeEach(() => {
		vi.useFakeTimers();
		inputs.delay = DELAY;
		inputs.enabled = true;
		setHidden = stubPageVisibility();
	});

	afterEach(() => {
		teardown?.();
		teardown = null;
		restorePageVisibility();
		vi.useRealTimers();
	});

	it('starts nothing while a run is out, and the next once it settles', async () => {
		const { run, calls } = heldRuns();
		const p = start(run);
		void p.now(); // before the first timed run is due
		await vi.advanceTimersByTimeAsync(DELAY * 5);
		expect(run).toHaveBeenCalledTimes(1);

		inputs.delay = DELAY / 2; // a delay change re-arms a waiting timer, never one beside a run
		flushSync();
		await vi.advanceTimersByTimeAsync(DELAY * 5);
		expect(run).toHaveBeenCalledTimes(1);

		calls[0].resolve();
		await vi.advanceTimersByTimeAsync(0);
		expect(run).toHaveBeenCalledTimes(2);
	});

	it('runs one delay after the last run started, however long that run took', async () => {
		const run = vi.fn(() => new Promise<void>((resolve) => setTimeout(resolve, 400)));
		start(run);

		await vi.advanceTimersByTimeAsync(DELAY - 1);
		expect(run).not.toHaveBeenCalled();
		await vi.advanceTimersByTimeAsync(1);
		expect(run).toHaveBeenCalledTimes(1);

		// Started at 1000 and settled at 1400: due at 2000, not 2400.
		await vi.advanceTimersByTimeAsync(DELAY - 1);
		expect(run).toHaveBeenCalledTimes(1);
		await vi.advanceTimersByTimeAsync(1);
		expect(run).toHaveBeenCalledTimes(2);
	});

	it('re-arms a waiting timer when the delay changes', async () => {
		inputs.delay = 30_000;
		const run = vi.fn(async () => {});
		start(run);
		await vi.advanceTimersByTimeAsync(1000);

		inputs.delay = 2000;
		flushSync();
		await vi.advanceTimersByTimeAsync(999);
		expect(run).not.toHaveBeenCalled();
		await vi.advanceTimersByTimeAsync(1);
		expect(run).toHaveBeenCalledTimes(1);
	});

	it('keeps following the delay after a change made while a run was out', async () => {
		inputs.delay = 30_000;
		const { run, calls } = heldRuns();
		const p = start(run);
		void p.now();
		inputs.delay = 20_000; // re-runs the effect beside the run in flight
		flushSync();
		calls[0].resolve();
		await vi.advanceTimersByTimeAsync(1000);

		inputs.delay = 2000;
		flushSync();
		await vi.advanceTimersByTimeAsync(1000);
		expect(run).toHaveBeenCalledTimes(2);
	});

	it('waits while disabled, and runs at once when enabled past its due time', async () => {
		inputs.enabled = false;
		const run = vi.fn(async () => {});
		start(run);

		await vi.advanceTimersByTimeAsync(DELAY * 3);
		expect(run).not.toHaveBeenCalled();

		inputs.enabled = true;
		flushSync();
		await vi.advanceTimersByTimeAsync(0);
		expect(run).toHaveBeenCalledTimes(1);
	});

	it('waits while the page is hidden, and catches up on return only when overdue', async () => {
		const run = vi.fn(async () => {});
		start(run);

		setHidden(true);
		await vi.advanceTimersByTimeAsync(500);
		setHidden(false);
		await vi.advanceTimersByTimeAsync(0);
		expect(run).not.toHaveBeenCalled(); // not due until 1000
		await vi.advanceTimersByTimeAsync(500);
		expect(run).toHaveBeenCalledTimes(1);

		setHidden(true);
		await vi.advanceTimersByTimeAsync(DELAY * 3);
		expect(run).toHaveBeenCalledTimes(1);
		setHidden(false);
		await vi.advanceTimersByTimeAsync(0);
		expect(run).toHaveBeenCalledTimes(2);
	});

	it('folds every now() during a run into one more run, and resolves once that settles', async () => {
		const { run, calls } = heldRuns();
		const p = start(run);
		void p.now();

		const first = track(p.now());
		const second = track(p.now());
		await vi.advanceTimersByTimeAsync(0);
		expect(run).toHaveBeenCalledTimes(1);

		calls[0].resolve();
		await vi.advanceTimersByTimeAsync(0);
		expect(run).toHaveBeenCalledTimes(2);
		expect(first()).toBe('pending');

		calls[1].resolve();
		await vi.advanceTimersByTimeAsync(0);
		expect(first()).toBe('settled');
		expect(second()).toBe('settled');
		expect(run).toHaveBeenCalledTimes(2);
	});

	it('folds a now() made as a run settles into the follow-up already queued', async () => {
		const { run, calls } = heldRuns();
		const p = start(run);
		const first = p.now();
		// Called back once the first run settles, before the queued follow-up starts.
		void first.then(() => p.now());
		void p.now();

		calls[0].resolve();
		await vi.advanceTimersByTimeAsync(0);
		expect(run).toHaveBeenCalledTimes(2);
	});

	it('runs on now() while disabled', async () => {
		inputs.enabled = false;
		const run = vi.fn(async () => {});
		const p = start(run);

		await p.now();
		expect(run).toHaveBeenCalledTimes(1);
	});

	it('gives each run a signal of its own', async () => {
		const { run, calls } = heldRuns();
		const p = start(run);
		void p.now();
		calls[0].resolve();
		await vi.advanceTimersByTimeAsync(0);
		void p.now();

		expect(calls[1].signal).not.toBe(calls[0].signal);
	});

	it('stop() aborts the run in flight and runs nothing more, a queued now() included', async () => {
		const { run, calls } = heldRuns();
		const p = start(run);
		void p.now();
		const queued = p.now();

		p.stop();
		expect(calls[0].signal.aborted).toBe(true);
		calls[0].reject(calls[0].signal.reason);
		await queued;
		await p.now();
		await vi.advanceTimersByTimeAsync(DELAY * 5);
		expect(run).toHaveBeenCalledTimes(1);
	});

	it('stops on unmount', async () => {
		const { run, calls } = heldRuns();
		const p = start(run);
		void p.now();

		teardown?.();
		teardown = null;
		expect(calls[0].signal.aborted).toBe(true);
		calls[0].reject(calls[0].signal.reason);
		await vi.advanceTimersByTimeAsync(DELAY * 5);
		expect(run).toHaveBeenCalledTimes(1);
	});

	it('gives a response that never starts to the read timeout before its own limit', () => {
		expect(RUN_LIMIT_MS).toBeGreaterThan(READ_TIMEOUT_MS);
	});

	it('gives up on a run still out after the run limit, and polls on', async () => {
		const { run, calls } = heldRuns();
		const p = start(run);
		void p.now();
		calls[0].signal.addEventListener('abort', () => calls[0].reject(calls[0].signal.reason));

		await vi.advanceTimersByTimeAsync(RUN_LIMIT_MS - 1);
		expect(calls[0].signal.aborted).toBe(false);
		await vi.advanceTimersByTimeAsync(1);
		expect(calls[0].signal.reason).toMatchObject({ name: 'TimeoutError' });
		await vi.advanceTimersByTimeAsync(DELAY);
		expect(run).toHaveBeenCalledTimes(2);
	});

	it('polls on after a run that throws', async () => {
		const failed = vi.spyOn(console, 'error').mockImplementation(() => {});
		const run = vi.fn(async () => {
			throw new Error('boom');
		});
		start(run);

		await vi.advanceTimersByTimeAsync(DELAY * 2);
		expect(run).toHaveBeenCalledTimes(2);
		expect(failed).toHaveBeenCalledTimes(2);
		failed.mockRestore();
	});
});
