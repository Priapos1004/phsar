/** Holds `.claude/rules/frontend.md`'s "An inline script carries the nonce". */
import { expect, it } from 'vitest';

const [template] = Object.values(
	import.meta.glob<string>('/src/app.html', { query: '?raw', import: 'default', eager: true }),
);

it('gives every script in app.html the nonce the browser asks for', () => {
	const scripts = template.match(/<script\b[^>]*>/gi) ?? [];

	expect(scripts).not.toHaveLength(0);
	for (const tag of scripts) expect(tag).toContain('nonce="%sveltekit.nonce%"');
});
