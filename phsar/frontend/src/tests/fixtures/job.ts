import type { AdminJobResponse, AdminJobsPage, Job } from '#lib/types/api.ts';

/** A job row with every field set; a suite overrides what its case is about. */
export function job(overrides: Partial<Job> = {}): Job {
	return {
		uuid: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',
		kind: 'user_scrape',
		version: 1,
		status: 'queued',
		payload: {},
		stage: null,
		items_total: null,
		items_done: 0,
		result_summary: null,
		error_message: null,
		created_at: '2026-05-09T10:00:00Z',
		started_at: null,
		finished_at: null,
		...overrides,
	};
}

/** The admin Jobs Log row: a job plus who requested it and its parent. */
export function adminJob(overrides: Partial<AdminJobResponse> = {}): AdminJobResponse {
	return { ...job(), requested_by_username: null, parent_job_uuid: null, ...overrides };
}

/** One page of the admin jobs list, holding exactly these rows. */
export function adminJobsPage(...items: AdminJobResponse[]): AdminJobsPage {
	return { items, total: items.length, limit: 50, offset: 0 };
}
