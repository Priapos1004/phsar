/**
 * `src/env.ts`'s refusal to start without a usable API URL. The URL is read only when the
 * server starts, so nothing short of starting it sees one missing.
 */
import { describe, it, expect, vi } from 'vitest';
import { variables } from '../env.ts';

// A started production server: neither `vite dev` nor the build's own run of the app.
vi.mock('$app/env', () => ({ browser: false, dev: false, building: false }));

const validate = (value: string | undefined) =>
	variables.PUBLIC_API_BASE_URL.schema['~standard'].validate(value);

describe('PUBLIC_API_BASE_URL', () => {
	it.each([
		['missing', undefined],
		['empty', ''],
		['not a URL', 'htps//api.example'],
		['not http or https', 'javascript:alert(1)'],
	])('stops the server when %s', (_label, value) => {
		expect(validate(value)).toHaveProperty('issues');
	});

	it('passes an http or https URL through unchanged', () => {
		expect(validate('https://api.example')).toEqual({ value: 'https://api.example' });
	});
});
