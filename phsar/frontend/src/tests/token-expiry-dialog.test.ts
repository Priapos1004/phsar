import { afterEach, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/svelte';
import TokenExpiryDialog from '#lib/components/TokenExpiryDialog.svelte';

afterEach(() => vi.restoreAllMocks());

it('focuses the panel, so a key meant for the page does not press "Log in"', async () => {
	// jsdom lays nothing out, so bits-ui would find nothing to tab to and fall back to the
	// panel whether or not the dialog asks for it.
	vi.spyOn(Element.prototype, 'getClientRects').mockReturnValue([{}] as unknown as DOMRectList);
	render(TokenExpiryDialog, { onLogin: vi.fn() });

	await waitFor(() => expect(screen.getByRole('dialog')).toHaveFocus());
});
