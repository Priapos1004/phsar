/** How long an armed control waits for its confirming click (frontend.md's confirm tiers). */
export const ARM_TIMEOUT_MS = 3000;

/** An armed control's tooltip, the same on every arm. */
export const ARMED_HINT = 'Click again to confirm';

/**
 * Whether a click is the second (or later) of a double-click, by the click event's `detail`.
 * It is never a choice: a two-step confirm draws its confirm where the first click landed. A
 * keyboard press reports 0.
 */
export const isRepeatClick = (clicks: number): boolean => clicks > 1;

/** A confirm-pair button's click handler, which ignores a repeat click (`isRepeatClick`). */
export function confirmClick(confirm: () => void): (e: MouseEvent) => void {
	return (e) => {
		if (!isRepeatClick(e.detail)) confirm();
	};
}

/**
 * Click-to-arm, frontend.md's click-to-arm tier. One per component, keyed by row, so arming
 * one row disarms the last. Create it during component init: its effect clears the timer on
 * unmount.
 */
export class Arm {
	#key = $state<string | null>(null);
	#timer: ReturnType<typeof setTimeout> | undefined;

	constructor() {
		$effect(() => () => clearTimeout(this.#timer));
	}

	armed(key: string): boolean {
		return this.#key === key;
	}

	/**
	 * Arms `key`, or runs `confirm` when `key` is already armed. `clicks` is the click event's
	 * `detail`, required so no caller can drop it: a repeat click never confirms, and the window
	 * restarts from it instead. Under a double-click setting of `ARM_TIMEOUT_MS` or slower, no
	 * mouse click can confirm; the keyboard still does.
	 */
	request(key: string, confirm: () => void, clicks: number) {
		if (this.#key === key && !isRepeatClick(clicks)) {
			this.disarm();
			confirm();
			return;
		}
		this.disarm();
		this.#key = key;
		this.#timer = setTimeout(() => (this.#key = null), ARM_TIMEOUT_MS);
	}

	disarm() {
		clearTimeout(this.#timer);
		this.#key = null;
	}
}
