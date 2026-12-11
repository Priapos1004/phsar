import { defineEnvVars } from '@sveltejs/kit/env';

// Read when the server starts rather than inlined (`static`), so production sets them on the
// container and a new value needs no rebuild. Each falls back to what local dev needs.
export const variables = defineEnvVars({
	PUBLIC_API_BASE_URL: {
		public: true,
		schema: (value) => value || 'http://localhost:8000',
		description: 'The backend API the browser calls.',
	},
	PUBLIC_APP_VERSION: {
		public: true,
		schema: (value) => value || 'dev',
		description: 'The release tag the footer and /health report.',
	},
});
