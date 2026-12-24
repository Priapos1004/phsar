import adapter from '@sveltejs/adapter-node';
import { vitePreprocess } from '@sveltejs/vite-plugin-svelte';
import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vitest/config';
import tailwindcss from '@tailwindcss/vite';

export default defineConfig(({ mode }) => ({
	plugins: [
		sveltekit({
			adapter: adapter(),
			preprocess: vitePreprocess(),
			// Stops most injected scripts from running, and so from acting as the signed-in user.
			// The rest stays open: a script that did run could still leak by navigating away, so
			// limiting API calls or images would gain little.
			csp: {
				directives: {
					'script-src': ['self'],
					'object-src': ['none'],
					'base-uri': ['self'],
					'frame-ancestors': ['none'],
				},
			},
		}),
		tailwindcss(),
	],
	// The browser floor (rules/frontend.md). The build lowers syntax to it but polyfills no API:
	// `Map.groupBy` (Chrome 117) and `AbortSignal.any` (Safari 17.4) set it, and Tailwind 4's CSS
	// needs Firefox 128. Below it sit 2017's iPhones and older devices.
	build: { target: ['chrome117', 'edge117', 'firefox128', 'safari17.4', 'ios17.4'] },
	test: {
		include: ['src/**/*.test.ts'],
		environment: 'jsdom',
		setupFiles: ['src/tests/setup.ts'],
		globals: true,
	},
	// The tests need Svelte's browser build under jsdom, and only the tests (Vitest runs in
	// `test` mode): a top-level `conditions` replaces Vite's default client list rather than
	// adding to it, which drops `development|production` — `esm-env` then can't tell the two
	// apart in the browser, and Svelte's dev warnings and `$app/env`'s `dev` go quiet.
	resolve: mode === 'test' ? { conditions: ['browser'] } : undefined,
}));
