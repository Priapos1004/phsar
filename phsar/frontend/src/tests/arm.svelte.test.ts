import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { flushSync } from 'svelte';
import { Arm, ARM_TIMEOUT_MS } from '#lib/utils/arm.svelte.ts';

describe('Arm', () => {
	let teardown: (() => void) | null = null;

	function create(): Arm {
		let arm!: Arm;
		teardown = $effect.root(() => {
			arm = new Arm();
		});
		flushSync();
		return arm;
	}

	beforeEach(() => {
		vi.useFakeTimers();
	});

	afterEach(() => {
		teardown?.();
		teardown = null;
		vi.useRealTimers();
	});

	it('confirms only on a second request for the same key, and disarms as it does', () => {
		const arm = create();
		const confirm = vi.fn();

		arm.request('a', confirm, 1);
		expect(confirm).not.toHaveBeenCalled();
		expect(arm.armed('a')).toBe(true);

		arm.request('a', confirm, 1);
		expect(confirm).toHaveBeenCalledOnce();
		expect(arm.armed('a')).toBe(false);
	});

	it('only arms on a double-click: its second click is not a choice', () => {
		const arm = create();
		const confirm = vi.fn();

		arm.request('a', confirm, 1);
		arm.request('a', confirm, 2);
		expect(confirm).not.toHaveBeenCalled();
		expect(arm.armed('a')).toBe(true);

		arm.request('a', confirm, 1);
		expect(confirm).toHaveBeenCalledOnce();
	});

	it('restarts its window from an ignored double-click', () => {
		const arm = create();
		arm.request('a', vi.fn(), 1);
		vi.advanceTimersByTime(ARM_TIMEOUT_MS - 1000);
		arm.request('a', vi.fn(), 2);

		vi.advanceTimersByTime(1000);
		expect(arm.armed('a')).toBe(true);
	});

	it('moves to another key, so the first needs two requests again', () => {
		const arm = create();
		const confirm = vi.fn();

		arm.request('a', confirm, 1);
		arm.request('b', confirm, 1);
		expect(arm.armed('a')).toBe(false);
		arm.request('a', confirm, 1);
		expect(confirm).not.toHaveBeenCalled();
	});

	it('disarms on its own after the timeout, so a stale arm cannot be confirmed', () => {
		const arm = create();
		const confirm = vi.fn();

		arm.request('a', confirm, 1);
		vi.advanceTimersByTime(ARM_TIMEOUT_MS - 1);
		expect(arm.armed('a')).toBe(true);
		vi.advanceTimersByTime(1);
		expect(arm.armed('a')).toBe(false);

		arm.request('a', confirm, 1);
		expect(confirm).not.toHaveBeenCalled();
	});

	it('gives a newly armed row its full window, clearing the timer before it', () => {
		const arm = create();
		arm.request('a', vi.fn(), 1);
		vi.advanceTimersByTime(ARM_TIMEOUT_MS - 1000);
		arm.request('b', vi.fn(), 1);

		vi.advanceTimersByTime(1000);
		expect(arm.armed('b')).toBe(true);
	});

	it('disarms on demand', () => {
		const arm = create();
		arm.request('a', vi.fn(), 1);
		arm.disarm();
		expect(arm.armed('a')).toBe(false);
	});

	it('clears its timer when its owner unmounts', () => {
		const arm = create();
		arm.request('a', vi.fn(), 1);
		teardown?.();
		teardown = null;

		// The timer would disarm it; still armed means the teardown cleared it.
		vi.advanceTimersByTime(ARM_TIMEOUT_MS);
		expect(arm.armed('a')).toBe(true);
	});
});
