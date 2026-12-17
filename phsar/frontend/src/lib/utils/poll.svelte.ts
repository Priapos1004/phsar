import { on } from 'svelte/events';
import { createSubscriber } from 'svelte/reactivity';

/**
 * How often the app's polls run, in one table so a new poll is chosen beside the others:
 * pollers with similar reasons should get similar values.
 */
export const POLL_MS = {
	/**
	 * While a job the poller shows is underway. A backup moves through its stages in
	 * a few seconds, so a slower pace skips stages. Affordable because it lasts only as long as
	 * the job, and a poll waits while the page is hidden.
	 */
	active: 1000,
	/** Otherwise, so a job started elsewhere (another tab, another admin, a cron) turns up within half a minute. */
	idle: 30_000,
	/**
	 * The maintenance status. A short window (a seasonal sweep can take seconds) would slip
	 * between two slower checks unseen. api.ts refreshes it at once on a maintenance 503, but
	 * only while the user is sending requests; this covers an idle session. Its own entry,
	 * since its reason is not idle cost: it must not move if `idle` does.
	 */
	maintenance: 30_000,
	/**
	 * The maintenance status while the server can't be reached: that check is the one poll on
	 * every page, signed out too, so it is what clears the banner once the server is back. One
	 * small public read per page.
	 */
	reconnect: 5000,
};

// One listener for every poll on the page, attached while any poll reads it.
const subscribeToVisibility = createSubscriber((update) => on(document, 'visibilitychange', update));

function pageHidden(): boolean {
	subscribeToVisibility();
	return document.hidden;
}

/**
 * api.ts's read timeout bounds the wait for a response's headers only, so a body that stalls
 * after them would hold a run, and with it the poll, for good. Ample for the small bodies a
 * poll reads. It stays above the read timeout, so a run of one read that never starts fails on
 * that timeout first; poll.svelte.test.ts holds the order. A literal, not derived from api.ts: an
 * import would leave it `NaN`, aborting every run at once, under any test whose mock of
 * api.ts leaves the timeout out.
 */
export const RUN_LIMIT_MS = 60_000;

interface PollOptions {
	delay: () => number;
	/** Always on when left out. */
	enabled?: () => boolean;
}

export interface Poll {
	/**
	 * Runs at once, or once more after the run in flight, whatever `enabled` or page visibility
	 * says. Resolves once that run settles.
	 */
	now(): Promise<void>;
	/** Aborts the run in flight and runs nothing more. */
	stop(): void;
}

/**
 * A repeating request, one run at a time. A run is due one delay after the last one
 * started, and waits while `enabled` is false or the page is hidden; a change to either,
 * or to the delay, re-arms a waiting timer, so a return to the page catches up at once on
 * an overdue run and not otherwise. Call it during component init: its effects re-arm the
 * timer and stop it on unmount.
 *
 * Each run gets a signal of its own, which `stop()` aborts, as does a run still out after
 * `RUN_LIMIT_MS`. A run must settle for the next to start, so it passes its signal to every
 * request it makes.
 */
export function poll(run: (signal: AbortSignal) => Promise<unknown>, options: PollOptions): Poll {
	// performance.now(), not Date.now(): the wall clock can jump back and stall every poll.
	let lastStart = performance.now();
	let current: { done: Promise<void>; controller: AbortController } | null = null;
	let followUp: Promise<void> | null = null;
	let timer: ReturnType<typeof setTimeout> | undefined;
	let stopped = false;

	function start(): Promise<void> {
		clearTimeout(timer);
		lastStart = performance.now();
		const controller = new AbortController();
		const limit = setTimeout(
			() => controller.abort(new DOMException('The poll gave up on a run.', 'TimeoutError')),
			RUN_LIMIT_MS,
		);
		const done = run(controller.signal)
			.then(
				() => {},
				(err: unknown) => {
					if (!controller.signal.aborted) console.error('Poll run failed:', err);
				},
			)
			.finally(() => {
				clearTimeout(limit);
				current = null;
				arm();
			});
		current = { done, controller };
		return done;
	}

	// Reads its inputs before it can return, so the effect below keeps tracking them; only
	// visibility goes unread while disabled, when nothing can arm and enabling re-runs the
	// effect. Never arms beside a run in flight: that run re-arms once it settles.
	function arm() {
		const delay = options.delay();
		const paused = !(options.enabled?.() ?? true) || pageHidden();
		clearTimeout(timer);
		if (stopped || current || paused) return;
		timer = setTimeout(start, Math.max(0, lastStart + delay - performance.now()));
	}

	function now(): Promise<void> {
		if (stopped) return Promise.resolve();
		// First: between a run settling and its follow-up starting, `current` is already null.
		if (followUp) return followUp;
		if (!current) return start();
		followUp = current.done.then(() => {
			followUp = null;
			return stopped ? undefined : start();
		});
		return followUp;
	}

	function stop() {
		stopped = true;
		clearTimeout(timer);
		current?.controller.abort();
	}

	$effect(arm);
	// Its own effect: an effect's teardown also runs before each re-run, so the one above
	// can't carry it.
	$effect(() => stop);

	return { now, stop };
}
