import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/svelte';
import { goto } from '$app/navigation';
import LoginPage from '../routes/login/+page.svelte';
import { fakeJwt } from './fixtures/jwt.ts';
import type { ResolvedNext } from '#lib/utils/returnTo.ts';

// Mock the auth store
vi.mock('#lib/stores/auth.ts', async () => {
	const { writable } = await import('svelte/store');
	return { token: writable(null) };
});

const tokenFor = (sub: string) => fakeJwt({ sub, role: 'user' });

/** Render the page as its load leaves it: `next` already resolved, or null. */
function renderLogin(next: string | null = null) {
	return render(LoginPage, { props: { params: {}, data: { next: next as ResolvedNext | null } } });
}

/** Fill the form and submit, with the server answering `sub`'s token. */
async function signIn(sub = 'sam', next: string | null = null) {
	globalThis.fetch = vi.fn().mockResolvedValueOnce({
		ok: true,
		json: () => Promise.resolve({ access_token: tokenFor(sub) }),
	});
	renderLogin(next);
	await fireEvent.input(screen.getByLabelText('Username'), { target: { value: sub } });
	await fireEvent.input(screen.getByLabelText('Password'), { target: { value: 'secret' } });
	await fireEvent.click(screen.getByRole('button', { name: 'Login' }));
}

describe('Login page', () => {
	const originalFetch = globalThis.fetch;

	beforeEach(() => {
		vi.restoreAllMocks();
		sessionStorage.clear();
	});

	afterEach(() => {
		globalThis.fetch = originalFetch;
	});

	it('renders login form with username, password, and submit button', () => {
		renderLogin();

		expect(screen.getByLabelText('Username')).toBeInTheDocument();
		expect(screen.getByLabelText('Password')).toBeInTheDocument();
		expect(screen.getByRole('button', { name: 'Login' })).toBeInTheDocument();
	});

	it('renders heading', () => {
		renderLogin();
		expect(screen.getByRole('heading', { name: 'Login' })).toBeInTheDocument();
	});

	it('username input accepts text', async () => {
		renderLogin();
		const input = screen.getByLabelText('Username') as HTMLInputElement;
		await fireEvent.input(input, { target: { value: 'testuser' } });
		expect(input.value).toBe('testuser');
	});

	it('password input is type password', () => {
		renderLogin();
		const input = screen.getByLabelText('Password') as HTMLInputElement;
		expect(input.type).toBe('password');
	});

	it('shows error message on failed login', async () => {
		globalThis.fetch = vi.fn().mockResolvedValueOnce({
			ok: false,
			json: () => Promise.resolve({ detail: 'Invalid credentials' }),
		});

		renderLogin();
		const usernameInput = screen.getByLabelText('Username');
		const passwordInput = screen.getByLabelText('Password');
		const submitBtn = screen.getByRole('button', { name: 'Login' });

		await fireEvent.input(usernameInput, { target: { value: 'wrong' } });
		await fireEvent.input(passwordInput, { target: { value: 'wrong' } });
		await fireEvent.click(submitBtn);

		// Wait for async login to complete
		await vi.waitFor(() => {
			expect(screen.getByText('Invalid credentials')).toBeInTheDocument();
		});
	});

	it('shows generic error on network failure', async () => {
		globalThis.fetch = vi.fn().mockRejectedValueOnce(new Error('Network error'));

		renderLogin();
		await fireEvent.input(screen.getByLabelText('Username'), { target: { value: 'user' } });
		await fireEvent.input(screen.getByLabelText('Password'), { target: { value: 'pass' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Login' }));

		await vi.waitFor(() => {
			expect(screen.getByText('An unexpected error occurred.')).toBeInTheDocument();
		});
	});

	it('calls fetch with correct URL and body on submit', async () => {
		globalThis.fetch = vi.fn().mockResolvedValueOnce({
			ok: true,
			json: () => Promise.resolve({ access_token: 'jwt-token' }),
		});

		renderLogin();
		await fireEvent.input(screen.getByLabelText('Username'), { target: { value: 'admin' } });
		await fireEvent.input(screen.getByLabelText('Password'), { target: { value: 'secret' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Login' }));

		await vi.waitFor(() => {
			expect(globalThis.fetch).toHaveBeenCalledWith(
				'http://localhost:8000/auth/login',
				expect.objectContaining({
					method: 'POST',
					headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
				})
			);
		});
	});
});

describe('Login page — returning to where the user was', () => {
	const originalFetch = globalThis.fetch;

	beforeEach(() => {
		vi.restoreAllMocks();
		sessionStorage.clear();
	});

	afterEach(() => {
		globalThis.fetch = originalFetch;
	});

	it('goes home when there is no next', async () => {
		await signIn();
		// `replace` throughout: browser-back must not return to a form the
		// user has already passed.
		await vi.waitFor(() => expect(goto).toHaveBeenCalledWith('/', { replace: true }));
	});

	it('returns to a valid next', async () => {
		await signIn('sam', '/anime?uuid=abc&from=watchlist');
		await vi.waitFor(() =>
			expect(goto).toHaveBeenCalledWith('/anime?uuid=abc&from=watchlist', { replace: true }),
		);
	});

	// One case for the verdict coupling; resume-session.test.ts owns every verdict
	// behind it.
	it('drops next when the stash belongs to another user', async () => {
		sessionStorage.setItem(
			'phsar.resume',
			JSON.stringify({ v: 1, owner: 'alex', at: Date.now(), filters: {} }),
		);
		await signIn('sam', '/watchlist?tab=stats');
		await vi.waitFor(() => expect(goto).toHaveBeenCalledWith('/', { replace: true }));
	});

	it('names the destination so a link recipient knows why they got a form', async () => {
		renderLogin('/anime?uuid=abc');
		expect(screen.getByText(/After signing in you'll be taken to the anime page/)).toBeInTheDocument();
	});

	it('says nothing when the user simply came to sign in', () => {
		renderLogin();
		expect(screen.queryByText(/After signing in/)).not.toBeInTheDocument();
	});

	it('carries next across to the register link', () => {
		renderLogin('/anime?uuid=abc');
		expect(screen.getByRole('link', { name: 'Register' })).toHaveAttribute(
			'href',
			`/register?next=${encodeURIComponent('/anime?uuid=abc')}`,
		);
	});
});
