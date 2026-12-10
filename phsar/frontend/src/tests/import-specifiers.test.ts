/**
 * Holds `.claude/rules/frontend.md`'s "Every import names its file".
 *
 * Nothing else does: Vite adds a missing extension, swaps a `.js` for the `.ts` beside it
 * and follows a relative path into `lib/` without complaint, so check, test and build all
 * pass on an import this test rejects.
 */
import { describe, it, expect } from 'vitest';

const sources = import.meta.glob<string>('/src/**/*.{ts,svelte}', {
	query: '?raw',
	import: 'default',
	eager: true
});
const files = new Set(Object.keys(import.meta.glob('/src/**/*.{ts,svelte,css,json}')));

// Static, side-effect and dynamic imports, re-exports, and the module ids Vitest mocks by.
const SPECIFIER =
	/(?:\bfrom|\bimport\s*\(?|\bvi\.(?:mock|doMock|unmock|importActual|importMock)(?:<[^\n]*?>)?\s*\()\s*['"]([^'"\n]+)['"]/g;

const THROUGH_LIB = 'reach lib/ through #lib/…';

const dirOf = (path: string) => path.slice(0, path.lastIndexOf('/'));

/** What is wrong with one specifier, or null. Packages and SvelteKit's other `$` modules are not checked. */
function problem(importer: string, spec: string): string | null {
	if (spec.startsWith('$lib')) return THROUGH_LIB;
	// SvelteKit generates `./$types` outside src/, so no file of that name exists.
	if (spec === './$types') return null;
	const relative = spec.startsWith('.');
	if (!relative && !spec.startsWith('#lib/')) return null;
	const target = relative
		? new URL(spec, `file://${importer}`).pathname
		: `/src/lib/${spec.slice('#lib/'.length)}`;
	if (!files.has(target)) return 'names no file, extension included';
	// The files of one shadcn component import each other relatively, as the CLI writes them.
	const withinOneUiComponent =
		importer.startsWith('/src/lib/components/ui/') && dirOf(importer) === dirOf(target);
	if (relative && target.startsWith('/src/lib/') && !withinOneUiComponent) return THROUGH_LIB;
	return null;
}

describe('import specifiers', () => {
	it('name an existing file and reach lib/ through #lib', () => {
		const violations: string[] = [];
		let found = 0;
		for (const [importer, text] of Object.entries(sources)) {
			for (const [, spec] of text.matchAll(SPECIFIER)) {
				found++;
				const why = problem(importer, spec);
				if (why) violations.push(`${importer}: '${spec}' — ${why}`);
			}
		}
		// A floor, so a glob or a pattern that stops matching can't pass by checking nothing.
		expect(found).toBeGreaterThan(1000);
		expect(violations).toEqual([]);
	});
});
