import { describe, it, expect } from 'vitest';
import {
	payloadSummary,
	unknownGenreTags,
	unknownMalValues,
	probeAttachedMedia,
	hentaiRemoved,
	deleteCandidatesRaised,
	refreshErrorTypes,
	refreshFailures,
	rowTintClass,
} from '#lib/utils/jobSummary.ts';
import type { AdminJobResponse, JobKind, JobResultSummary, JobStatus } from '#lib/types/api.ts';

function row(over: {
	kind: JobKind;
	version?: number;
	status?: JobStatus;
	payload?: Record<string, unknown>;
	result_summary?: JobResultSummary | null;
}): AdminJobResponse {
	return {
		uuid: 'u1',
		kind: over.kind,
		version: over.version ?? 1,
		status: over.status ?? 'succeeded',
		payload: over.payload ?? {},
		stage: null,
		items_total: null,
		items_done: 0,
		result_summary: over.result_summary ?? null,
		error_message: null,
		created_at: '2026-07-27T00:00:00Z',
		started_at: null,
		finished_at: null,
		requested_by_username: null,
		parent_job_uuid: null,
	};
}

describe('payloadSummary — season sweeps', () => {
	// Both kinds run the same dispatcher and write the same summary, so an
	// upcoming_sweep must render exactly what a seasonal_sweep does. It didn't
	// before v0.15.3 (the branch was gated on the seasonal_sweep literal).
	const summary = {
		season_year: 2026,
		season_name: 'Fall',
		season_entries: 69,
		new_entries_enqueued: 64,
		dedup_skipped: 5,
	};

	it('renders identically for seasonal_sweep and upcoming_sweep', () => {
		const expected =
			'Fall 2026 · 69 entries · 64 new · 5 known';
		expect(payloadSummary(row({ kind: 'seasonal_sweep', result_summary: summary }))).toBe(expected);
		expect(payloadSummary(row({ kind: 'upcoming_sweep', result_summary: summary }))).toBe(expected);
	});

	it('drops the season prefix on a pre-v0.15.3 row that lacks the additive keys', () => {
		const legacy = { season_entries: 163, new_entries_enqueued: 2, dedup_skipped: 161 };
		expect(payloadSummary(row({ kind: 'upcoming_sweep', result_summary: legacy }))).toBe(
			'163 entries · 2 new · 161 known',
		);
	});

	it('drops the prefix when only half the season pair is present', () => {
		const half = { season_name: 'Fall', season_entries: 1, new_entries_enqueued: 1, dedup_skipped: 0 };
		expect(payloadSummary(row({ kind: 'seasonal_sweep', result_summary: half }))).toBe(
			'1 entries · 1 new · 0 known',
		);
	});

	const bareFailure = { retryable: true, error_category: 'upstream_outage' as const };

	it('keeps the counts of a sweep that stopped, and says nothing for a bare failure', () => {
		expect(
			payloadSummary(row({ kind: 'upcoming_sweep', status: 'failed', result_summary: summary })),
		).toBe('Fall 2026 · 69 entries · 64 new · 5 known');
		expect(payloadSummary(row({ kind: 'upcoming_sweep', status: 'failed', result_summary: bareFailure }))).toBe('');
	});
});

describe('payloadSummary — backup / restore', () => {
	it('appends the dump size to a backup', () => {
		const s = { filename: 'phsar-20260628-143406-manual.dump', size_bytes: 7431529 };
		expect(payloadSummary(row({ kind: 'backup', result_summary: s }))).toBe(
			'phsar-20260628-143406-manual.dump · 7.1 MB',
		);
	});

	it('names the dump a restore restored from', () => {
		// The backend's restore summary is EXACTLY these two keys — no `filename`,
		// which is why reading that one blanked the cell.
		const s = {
			restored_from: 'phsar-20260616-122017-manual.dump',
			pre_restore_snapshot: 'phsar-20260616-122015-pre-restore.dump',
		};
		expect(payloadSummary(row({ kind: 'restore', result_summary: s }))).toBe(
			'phsar-20260616-122017-manual.dump',
		);
	});

	it('is empty when the summary carries no filename', () => {
		expect(payloadSummary(row({ kind: 'backup', result_summary: {} }))).toBe('');
		expect(payloadSummary(row({ kind: 'backup', result_summary: null }))).toBe('');
		expect(payloadSummary(row({ kind: 'restore', result_summary: {} }))).toBe('');
	});
});

describe('payloadSummary — galaxy_rebuild', () => {
	const summary = { trained: 1595, predicted: 369, sectors: 15, regions: 54, names_carried: 60 };

	it('reports the map and how far a refit moved it', () => {
		expect(
			payloadSummary(row({ kind: 'galaxy_rebuild', result_summary: { ...summary, median_movement: 0.073 } })),
		).toBe('15 sectors · 54 regions · 1595 fitted + 369 placed · 60 names kept · moved 7%');
	});

	it('leaves movement out of a first fit', () => {
		expect(payloadSummary(row({ kind: 'galaxy_rebuild', result_summary: summary }))).toBe(
			'15 sectors · 54 regions · 1595 fitted + 369 placed · 60 names kept',
		);
	});

	it('is empty before the fit has finished, and for a bare failure', () => {
		expect(payloadSummary(row({ kind: 'galaxy_rebuild', status: 'running' }))).toBe('');
		expect(payloadSummary(row({ kind: 'galaxy_rebuild', status: 'failed', result_summary: { retryable: false } }))).toBe('');
	});

	const dropped = [
		{ name: 'Seinen Classics', level: 'region', went_to: [{ number: 3, label: 'Auto region', share: 0.5 }] },
		{ name: 'Modern Mecha', level: 'region', went_to: [] },
	];

	it('counts the names a refit dropped, beside the ones it kept', () => {
		expect(
			payloadSummary(row({
				kind: 'galaxy_rebuild', version: 2,
				result_summary: { ...summary, names_dropped: dropped, median_movement: 0.073 },
			})),
		).toBe('15 sectors · 54 regions · 1595 fitted + 369 placed · 60 names kept · 2 names dropped · moved 7%');
	});

	it('says nothing of dropped names when none were', () => {
		expect(payloadSummary(row({
			kind: 'galaxy_rebuild', version: 2, result_summary: { ...summary, names_dropped: [] },
		}))).toBe('15 sectors · 54 regions · 1595 fitted + 369 placed · 60 names kept');
	});
});

describe('payloadSummary — recommender_refresh', () => {
	const failure = (user_uuid: string, error = 'KeyError: 1') => ({ user_uuid, error, at: 'recommender_compute.py:812' });
	const twoFailed = { users: 5, refreshed: 3, failed_users: [failure('a'), failure('b')] };

	it('counts the rankings refreshed, and the failed ones when there are any', () => {
		expect(payloadSummary(row({ kind: 'recommender_refresh', result_summary: { ...twoFailed, refreshed: 12 } }))).toBe(
			'12 rankings refreshed · 2 failed',
		);
		expect(payloadSummary(row({ kind: 'recommender_refresh', result_summary: { refreshed: 1, failed_users: [] } }))).toBe(
			'1 ranking refreshed',
		);
	});

	it('keeps the counts on a refresh that stopped, and says nothing before any', () => {
		expect(payloadSummary(row({ kind: 'recommender_refresh', status: 'failed', result_summary: twoFailed }))).toBe(
			'3 rankings refreshed · 2 failed',
		);
		expect(payloadSummary(row({ kind: 'recommender_refresh', status: 'failed', result_summary: { retryable: true } }))).toBe(
			'',
		);
	});

	it('names each distinct error type once, without its message', () => {
		expect(
			refreshErrorTypes(row({
				kind: 'recommender_refresh',
				result_summary: {
					failed_users: [failure('a', 'KeyError: 1'), failure('b', 'IndexError: 9'), failure('c', 'KeyError: 2')],
				},
			})),
		).toEqual(['KeyError', 'IndexError']);
		expect(refreshErrorTypes(row({ kind: 'galaxy_rebuild', result_summary: { failed_users: [failure('a', 'x')] } }))).toEqual([]);
	});

	it('names no error types on a refresh that stopped, whose own error says it', () => {
		expect(refreshErrorTypes(row({ kind: 'recommender_refresh', status: 'failed', result_summary: twoFailed }))).toEqual([]);
	});

	it('counts the failures for the amber tint, on its own kind only', () => {
		expect(refreshFailures(row({ kind: 'recommender_refresh', status: 'failed', result_summary: twoFailed }))).toBe(2);
		expect(refreshFailures(row({ kind: 'galaxy_rebuild', result_summary: twoFailed }))).toBe(0);
	});
});

describe('payloadSummary — user_scrape', () => {
	it('shows the counts with the query', () => {
		expect(
			payloadSummary(
				row({
					kind: 'user_scrape',
					payload: { query: 'Zenshu' },
					result_summary: { anime_count: 1, media_count: 3 },
				}),
			),
		).toBe('+1 anime · +3 media ("Zenshu")');
	});

	it('falls back to the bare query while queued', () => {
		expect(
			payloadSummary(row({ kind: 'user_scrape', status: 'queued', payload: { query: 'Zenshu' } })),
		).toBe('"Zenshu"');
	});
});

describe('payloadSummary — update_sweep version eras', () => {
	const sweep = (version: number, result_summary: JobResultSummary) =>
		payloadSummary(row({ kind: 'update_sweep', version, result_summary }));

	it('v5+ reads the media-grained counters', () => {
		expect(
			sweep(7, {
				counters: { media_refreshed: 42, media_with_dynamic_changes: 8, media_with_static_changes: 2 },
			}),
		).toBe('42 media refreshed · 8 media w/ dynamic · 2 media w/ static');
	});

	it('v2–v4 keeps the anime-grained keys', () => {
		expect(sweep(4, { counters: { anime_refreshed: 10, anime_with_dynamic_changes: 3 } })).toBe(
			'10 touched · 3 anime w/ dynamic',
		);
	});

	it('v1 falls back to the flat pre-rework shape', () => {
		expect(sweep(1, { anime_refreshed: 5, anime_changed: 2, metadata_changed_media: 1 })).toBe(
			'refreshed 5 anime · 2 changed · 1 media updated',
		);
	});

	it('omits zero-valued optional segments', () => {
		expect(sweep(7, { counters: { media_refreshed: 3 } })).toBe('3 media refreshed');
	});
});

describe('row-level signals', () => {
	it('unknownGenreTags tolerates a missing or malformed list', () => {
		expect(unknownGenreTags(row({ kind: 'update_sweep', result_summary: { unknown_genre_tags: ['Ecchi'] } }))).toEqual(['Ecchi']);
		expect(unknownGenreTags(row({ kind: 'update_sweep', result_summary: {} }))).toEqual([]);
		expect(unknownGenreTags(row({ kind: 'update_sweep', result_summary: { unknown_genre_tags: 'Ecchi' } }))).toEqual([]);
	});

	it('unknownMalValues tolerates a missing or malformed list', () => {
		const sweepRow = (summary: Record<string, unknown>) => row({ kind: 'update_sweep', version: 10, result_summary: summary });
		expect(unknownMalValues(sweepRow({ unknown_mal_values: ['original_source: web_comic'] }))).toEqual(['original_source: web_comic']);
		expect(unknownMalValues(sweepRow({}))).toEqual([]);
		expect(unknownMalValues(sweepRow({ unknown_mal_values: 'original_source: web_comic' }))).toEqual([]);
	});

	it('probeAttachedMedia / hentaiRemoved default to 0 on older versions', () => {
		const r = row({ kind: 'update_sweep', version: 5, result_summary: { counters: {} } });
		expect(probeAttachedMedia(r)).toBe(0);
		expect(hentaiRemoved(r)).toBe(0);
		const v7 = row({
			kind: 'update_sweep',
			version: 7,
			result_summary: { counters: { probe_attached_media_count: 4, hentai_removed_count: 1 } },
		});
		expect(probeAttachedMedia(v7)).toBe(4);
		expect(hentaiRemoved(v7)).toBe(1);
	});

	it('rowTintClass is single-winner: hentai > delete > unknown tags > probe', () => {
		// Each case keeps every LOWER-priority signal set, so a rank that
		// silently stopped winning would fall through to the next tint rather
		// than pass by accident.
		expect(rowTintClass(1, 5, 3, 2)).toContain('rose');
		expect(rowTintClass(0, 5, 3, 2)).toContain('violet');
		expect(rowTintClass(0, 5, 3, 0)).toContain('amber');
		expect(rowTintClass(0, 0, 3, 0)).toContain('blue');
		expect(rowTintClass(0, 0, 0, 0)).toBe('');
	});

	it('deleteCandidatesRaised reads the v8 counter and 0-defaults before it', () => {
		const v8 = row({
			kind: 'update_sweep',
			version: 8,
			result_summary: { counters: { delete_candidates_raised: 3 } } as JobResultSummary,
		});
		expect(deleteCandidatesRaised(v8)).toBe(3);
		// A pre-v8 row simply omits the key — that must read as 0, not NaN.
		const v7 = row({
			kind: 'update_sweep',
			version: 7,
			result_summary: { counters: { hentai_removed_count: 1 } } as JobResultSummary,
		});
		expect(deleteCandidatesRaised(v7)).toBe(0);
		expect(deleteCandidatesRaised(row({ kind: 'update_sweep' }))).toBe(0);
	});
});
