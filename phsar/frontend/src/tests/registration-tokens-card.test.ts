import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/svelte';
import RegistrationTokensCard from '#lib/components/admin/RegistrationTokensCard.svelte';
import type { RegistrationTokenListItem } from '#lib/types/api.ts';
import { jsonResponse } from './fixtures/response.ts';

const activeToken: RegistrationTokenListItem = {
	uuid: '55555555-5555-5555-5555-555555555555',
	token: 'tok',
	role: 'user',
	status: 'active',
	created_by: 'admin',
	created_at: '2026-12-01T10:00:00Z',
	expires_on: '2026-12-31',
	used_by: null,
	used_at: null,
};

describe('RegistrationTokensCard', () => {
	const originalFetch = globalThis.fetch;

	afterEach(() => {
		globalThis.fetch = originalFetch;
	});

	it('deletes a token only on a second click, once armed', async () => {
		globalThis.fetch = vi.fn(async () => jsonResponse([activeToken])) as unknown as typeof fetch;
		render(RegistrationTokensCard);
		await vi.waitFor(() => expect(screen.getByRole('button', { name: 'Delete token' })).toBeInTheDocument());
		const deletes = () =>
			vi.mocked(globalThis.fetch).mock.calls.filter(([, init]) => init?.method === 'DELETE');

		await fireEvent.click(screen.getByRole('button', { name: 'Delete token' }));
		expect(deletes()).toHaveLength(0);

		await fireEvent.click(screen.getByRole('button', { name: 'Confirm: Delete token' }));
		expect(deletes()).toHaveLength(1);
	});
});
