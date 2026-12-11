import '@testing-library/jest-dom/vitest';
import { afterEach, vi } from 'vitest';

// bits-ui's body-scroll-lock (Dialog/Popover) schedules a ~24ms real setTimeout
// to restore <body> styles when a locked component unmounts. If that unmount is
// the last thing a test file does, the timer can fire AFTER jsdom is torn down
// → an uncaught "document is not defined". This afterEach runs after Testing
// Library's auto-unmount (setup files register their hooks earliest and vitest
// runs afterEach LIFO), so when a lock is still pending — `overflow:hidden`
// lingers until the deferred restore — we flush it inside the live-document
// window. No-op for the common no-dialog test, so the wait lands only where a
// dialog actually opened.
afterEach(async () => {
	if (typeof document !== 'undefined' && document.body.style.overflow === 'hidden') {
		await new Promise((resolve) => setTimeout(resolve, 30));
	}
});

// jsdom has no matchMedia, and Svelte's `MediaQuery` calls it on construction. Nothing
// matches, so a component that reads the width renders its phone form under test.
if (typeof window.matchMedia === 'undefined') {
	window.matchMedia = ((media: string) => ({
		matches: false, media, addEventListener: () => {}, removeEventListener: () => {},
	})) as unknown as typeof window.matchMedia;
}

// Polyfill Web Animations API for jsdom
if (typeof Element.prototype.animate === 'undefined') {
	Element.prototype.animate = () => ({ cancel: () => {}, finished: Promise.resolve() }) as any;
}

// Mock $app/navigation. `goto` returns a promise, as the real one does: callers chain on it.
vi.mock('$app/navigation', () => ({
	goto: vi.fn(async () => {}),
	afterNavigate: vi.fn(),
}));

// Mock $app/paths. Every path matches a route unless a test says otherwise.
vi.mock('$app/paths', () => ({
	match: vi.fn(async () => ({ id: '/', params: {} })),
}));

// Mock $app/env
vi.mock('$app/env', () => ({
	browser: true,
	dev: true,
}));

// Mock $app/state. No navigation is in flight.
vi.mock('$app/state', () => ({
	navigating: { complete: null },
	page: {
		url: new URL('http://localhost:5173'),
		params: {},
		route: { id: '/' },
		status: 200,
		error: null,
		data: {},
		form: null,
	},
}));

// Mock $app/env/public
vi.mock('$app/env/public', () => ({
	PUBLIC_API_BASE_URL: 'http://localhost:8000',
	PUBLIC_APP_VERSION: 'dev',
}));

// jsdom has no Range.getClientRects, which `hugLines` measures with; no rects reads as text
// on one line, which it leaves alone.
Range.prototype.getClientRects ??= () => [] as unknown as DOMRectList;

// jsdom has no ResizeObserver, which Svelte's `bind:clientHeight` needs; a size never
// changes without layout anyway, so an observer that never fires is the faithful stand-in.
globalThis.ResizeObserver ??= class {
	observe() {}
	unobserve() {}
	disconnect() {}
};
