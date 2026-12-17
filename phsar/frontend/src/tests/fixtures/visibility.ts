import { flushSync } from 'svelte';

let hidden = false;

/**
 * Stubs `document.hidden` (jsdom's is always false) and returns a switch that changes it
 * and fires `visibilitychange`, as a browser tab switch does. Effects flush at once, so a
 * timer they arm is set before the test's next advance. Undo with `restorePageVisibility`.
 */
export function stubPageVisibility(): (value: boolean) => void {
	hidden = false;
	Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden });
	return (value) => {
		hidden = value;
		document.dispatchEvent(new Event('visibilitychange'));
		flushSync();
	};
}

export function restorePageVisibility() {
	Reflect.deleteProperty(document, 'hidden');
}
