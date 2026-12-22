/** Holds `.claude/rules/frontend.md`'s "A page takes a row's id in the query". */
import { it, expect } from 'vitest';

// Each names one of a closed set the app defines, never a row.
const CLOSED_SET_ROUTES = ['browse/[key]'];

const routes = new Set(
	Object.keys(import.meta.glob('/src/routes/**/+*.{svelte,ts}')).map((file) =>
		file.slice('/src/routes/'.length, file.lastIndexOf('/')),
	),
);

it('no page route takes an id in its path', () => {
	for (const route of CLOSED_SET_ROUTES) expect(routes, 'a closed-set route moved').toContain(route);
	expect([...routes].filter((r) => r.includes('[') && !CLOSED_SET_ROUTES.includes(r))).toEqual([]);
});
