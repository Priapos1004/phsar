/** Holds `.claude/rules/frontend.md`'s "Every package is a devDependency". */
import { describe, it, expect } from 'vitest';

const [pkg] = Object.values(
	import.meta.glob<{ dependencies?: Record<string, string> }>('/package.json', {
		import: 'default',
		eager: true
	})
);

describe('package.json', () => {
	it('lists every package under devDependencies', () => {
		expect(pkg.dependencies ?? {}).toEqual({});
	});
});
