/** Pure `AdminJobResponse` → display-string/number helpers for the admin Jobs Log.
 *
 * Lives outside the component so the kind- and version-dispatching is unit-testable
 * (the same reason `mediaChangeSort` and the `adminJobsFilter` sanitizers do):
 * `payloadSummary` alone branches across every job kind and 3 `update_sweep` schema
 * eras, which drifts silently while it can only be exercised by clicking. */

import { formatBytes } from '#lib/utils/formatString.ts';
import type {
	AdminJobResponse,
	BackupResultSummary,
	GalaxyRebuildSummary,
	RecommenderRefreshFailure,
	RecommenderRefreshSummary,
	RestoreResultSummary,
} from '#lib/types/api.ts';

/** JSONB lookups land as `unknown` per the JobResultSummary index signature;
 * this narrows safely so the formatters don't crash on legacy/malformed rows. */
const num = (v: unknown): number => (typeof v === 'number' ? v : 0);

/** One formatter per kind, keyed on the CLOSED `JobKind` union rather than an
 * if-ladder: a new kind is then a compile error here instead of a silently blank
 * Detail cell, which is the failure this file exists to prevent. The two season
 * kinds share one dispatcher, so they share one formatter.
 *
 * Each keys on its own keys being present, never on the status: a job stopped
 * part-way keeps what it gathered, and `mark_failed` writes `retryable` onto every
 * failed row (and `error_category` when it classified the error), so a merely
 * present summary would read a bare failure as zeros. */
const SUMMARY: Record<AdminJobResponse['kind'], (row: AdminJobResponse) => string> = {
	user_scrape: (row) => {
		const q = typeof row.payload?.query === 'string' ? `"${row.payload.query}"` : '';
		if (typeof row.result_summary?.anime_count === 'number') {
			const a = row.result_summary.anime_count;
			const m = num(row.result_summary.media_count);
			return `+${a} anime · +${m} media${q ? ` (${q})` : ''}`;
		}
		return q;
	},
	backup: (row) => {
		const s = row.result_summary as BackupResultSummary | null;
		if (typeof s?.filename !== 'string') return '';
		return typeof s.size_bytes === 'number'
			? `${s.filename} · ${formatBytes(s.size_bytes)}`
			: s.filename;
	},
	// Keyed `restored_from`, where `backup` uses `filename` — "the dump I read" and
	// "the dump I wrote" are different facts, so the two kinds share no shape.
	restore: (row) => {
		const s = row.result_summary as RestoreResultSummary | null;
		return typeof s?.restored_from === 'string' ? s.restored_from : '';
	},
	galaxy_rebuild: (row) => {
		const s = row.result_summary as GalaxyRebuildSummary | null;
		if (typeof s?.sectors !== 'number') return '';
		const parts = [
			`${s.sectors} sectors · ${num(s.regions)} regions`,
			`${num(s.trained)} fitted + ${num(s.predicted)} placed`,
			`${num(s.names_carried)} names kept`,
		];
		const dropped = Array.isArray(s.names_dropped) ? s.names_dropped.length : 0;
		if (dropped > 0) parts.push(`${dropped} names dropped`);
		if (typeof s.median_movement === 'number') {
			parts.push(`moved ${Math.round(s.median_movement * 100)}%`);
		}
		return parts.join(' · ');
	},
	recommender_refresh: (row) => {
		const s = row.result_summary as RecommenderRefreshSummary | null;
		if (typeof s?.refreshed !== 'number') return '';
		const n = s.refreshed;
		const failed = refreshFailures(row);
		return `${n} ${n === 1 ? 'ranking' : 'rankings'} refreshed${failed > 0 ? ` · ${failed} failed` : ''}`;
	},
	update_sweep: (row) => updateSweepSummary(row),
	seasonal_sweep: (row) => seasonSweepSummary(row),
	upcoming_sweep: (row) => seasonSweepSummary(row),
};

/** The Detail cell: a one-line, kind- and version-aware précis of the job's
 * `result_summary`. Empty string when the kind carries nothing worth a line
 * (or the job hasn't finished). */
export function payloadSummary(row: AdminJobResponse): string {
	// A row whose kind this build doesn't know (older frontend, newer backend)
	// renders blank rather than throwing.
	return SUMMARY[row.kind]?.(row) ?? '';
}

function updateSweepSummary(row: AdminJobResponse): string {
	const s = row.result_summary;
	// v2 (post-v0.14.5) nests aggregate counts under `counters` and carries
	// per-media diffs the detail page renders. v1 rows pre-date the rework —
	// fall back to the flat shape.
	if (row.version >= 2) {
		if (!s?.counters) return '';
		const c = s.counters as Record<string, unknown>;
		// v5 (v0.14.8) went media-grained: anime_refreshed → media_refreshed
		// and the anime_with_dynamic rollup → media_with_dynamic. Earlier
		// versions keep their anime-grained keys so historical rows stay
		// accurate.
		const mediaGrained = row.version >= 5;
		const refreshed = mediaGrained ? num(c.media_refreshed) : num(c.anime_refreshed);
		const refreshedLabel = mediaGrained ? 'media refreshed' : 'touched';
		const dyn = mediaGrained ? num(c.media_with_dynamic_changes) : num(c.anime_with_dynamic_changes);
		const dynLabel = mediaGrained ? 'media w/ dynamic' : 'anime w/ dynamic';
		const staticMedia = num(c.media_with_static_changes);
		// Anime-changes + probe-attachments deliberately omitted from this
		// one-line summary — they overflowed the cell, and attachments
		// already surface via the blue row subline (v6); the full
		// breakdown lives on the detail page.
		const parts = [`${refreshed} ${refreshedLabel}`];
		if (dyn > 0) parts.push(`${dyn} ${dynLabel}`);
		if (staticMedia > 0) parts.push(`${staticMedia} media w/ static`);
		return parts.join(' · ');
	}
	if (typeof s?.anime_refreshed !== 'number') return '';
	const parts = [`refreshed ${s.anime_refreshed} anime`, `${num(s.anime_changed)} changed`];
	const metadataChanged = num(s.metadata_changed_media);
	if (metadataChanged > 0) parts.push(`${metadataChanged} media updated`);
	return parts.join(' · ');
}

function seasonSweepSummary(row: AdminJobResponse): string {
	const s = row.result_summary;
	if (typeof s?.season_entries !== 'number') return '';
	// season_name/_year are additive v0.15.3 keys (no version bump), so an older
	// row drops the prefix instead of rendering "undefined NaN".
	const season =
		typeof s.season_name === 'string' && typeof s.season_year === 'number'
			? `${s.season_name} ${s.season_year} · `
			: '';
	// Short words, so the summary fits the Jobs Log's Detail column untruncated.
	return `${season}${num(s.season_entries)} entries · ${num(s.new_entries_enqueued)} new · ${num(s.dedup_skipped)} known`;
}

/** v3+ sweeps expose a deduplicated list of MAL genre tags the seeder
 * doesn't know yet. Surfaced at the row level so the admin can spot which
 * sweeps need a seeder update without drilling in. */
export function unknownGenreTags(row: AdminJobResponse): string[] {
	const tags = row.result_summary?.unknown_genre_tags;
	return Array.isArray(tags) ? (tags as string[]) : [];
}

/** v10+ sweeps report MAL codes with no enum member, as `column: code` — the
 * sibling of `unknownGenreTags`. */
export function unknownMalValues(row: AdminJobResponse): string[] {
	const values = row.result_summary?.unknown_mal_values;
	return Array.isArray(values) ? (values as string[]) : [];
}

/** v6+ sweeps report how many media the relations probe attached. Surfaced
 * at the row level (blue, informational) so the admin spots which sweeps grew
 * the catalog without drilling in — sibling to the amber unknown-genre-tags
 * treatment. Media-grained, so pre-v6 rows (which only carried an
 * anime-grained count) stay un-tinted. */
export function probeAttachedMedia(row: AdminJobResponse): number {
	const counters = row.result_summary?.counters as Record<string, unknown> | undefined;
	return num(counters?.probe_attached_media_count);
}

/** v7+ sweeps report how many anime were deleted for flipping to Hentai — a
 * notable destructive event, so it outranks the amber/blue tints (rose).
 * Pre-v7 rows omit the counter → 0 → no tint. */
export function hentaiRemoved(row: AdminJobResponse): number {
	const counters = row.result_summary?.counters as Record<string, unknown> | undefined;
	return num(counters?.hentai_removed_count);
}

/** v8+ sweeps report how many delete candidates they raised — media MAL 404'd
 * plus the end-of-sweep low-signal pass. Nothing was deleted: this is queue
 * depth waiting on an admin decision, which is why it tints the row.
 * Pre-v8 rows omit the counter → 0 → no tint. */
export function deleteCandidatesRaised(row: AdminJobResponse): number {
	const counters = row.result_summary?.counters as Record<string, unknown> | undefined;
	return num(counters?.delete_candidates_raised);
}

function refreshFailedUsers(row: AdminJobResponse): RecommenderRefreshFailure[] {
	if (row.kind !== 'recommender_refresh') return [];
	const failures = (row.result_summary as RecommenderRefreshSummary | null)?.failed_users;
	return Array.isArray(failures) ? failures : [];
}

/** The rankings a recommender refresh skipped because their replay failed. */
export function refreshFailures(row: AdminJobResponse): number {
	return refreshFailedUsers(row).length;
}

/** A recommender refresh's distinct error types, `KeyError`: the row stays lean,
 * and the job's detail page carries each message and where it was raised. None on
 * a refresh that stopped, whose own error says it instead. */
export function refreshErrorTypes(row: AdminJobResponse): string[] {
	if (row.status === 'failed') return [];
	return [...new Set(refreshFailedUsers(row).map((f) => f.error.split(':')[0]))];
}

/** Mutually-exclusive row tint in priority order: hentai-removal (rose,
 * destructive) > delete-candidates (violet, needs a decision) > unknown genre
 * tags or MAL values, or rankings that failed to refresh (amber, something to
 * look into) > probe-attach (blue, informational).
 *
 * Violet outranks amber because a pending destructive decision is worth more of
 * the admin's attention than an amber warning, and sits below rose because rose
 * reports something already carried out rather than something still to do.
 *
 * The row sublines are additive (each renders independently); only the
 * background tint is single-winner. */
export function rowTintClass(
	hentaiCount: number,
	warningCount: number,
	probeMedia: number,
	deleteCandidates: number,
): string {
	if (hentaiCount > 0) return 'bg-rose-500/15 border-l-2 border-l-rose-400';
	if (deleteCandidates > 0) return 'bg-violet-500/15 border-l-2 border-l-violet-400';
	if (warningCount > 0) return 'bg-amber-500/15 border-l-2 border-l-amber-400';
	if (probeMedia > 0) return 'bg-blue-500/10 border-l-2 border-l-blue-400';
	return '';
}
