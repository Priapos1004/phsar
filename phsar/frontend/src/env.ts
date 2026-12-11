import { building, dev } from '$app/env';
import { defineEnvVars } from '@sveltejs/kit/env';

// Read when the server starts rather than inlined (`static`), so production sets them on the
// container and a new value needs no rebuild.
export const variables = defineEnvVars({
	PUBLIC_API_BASE_URL: {
		public: true,
		// Only `vite dev` and the build's own run of the app (`building`) fall back. A server
		// started without it, or with a malformed one, stops at startup rather than serving
		// pages whose every API call fails.
		schema: (value = '') => {
			if (!value && (dev || building)) return 'http://localhost:8000';
			const { protocol } = URL.parse(value) ?? {};
			if (protocol !== 'http:' && protocol !== 'https:') {
				throw new Error(
					`PUBLIC_API_BASE_URL must be an http or https URL; it is ${value ? `"${value}"` : 'not set'}.`,
				);
			}
			return value;
		},
		description: 'The backend API the browser calls.',
	},
	PUBLIC_APP_VERSION: {
		public: true,
		schema: (value) => value || 'dev',
		description: 'The release tag the footer and /health report.',
	},
});
