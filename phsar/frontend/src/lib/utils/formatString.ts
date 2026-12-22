import { RELATION_TYPE_LABELS } from '#lib/utils/chartColors.ts';
import { WATCH_STATUS_OPTIONS, type JobKind, type WatchStatus } from '#lib/types/api.ts';

/** Labels for the distinct tiers in the backend's AGE_RATING_TIERS. */
export const AGE_RATING_LABELS: Record<number, string> = {
	0: 'All Ages',
	6: 'PG',
	13: 'PG-13',
	17: 'R-17+',
	18: 'R+',
};

/** Formats a raw relation_type value to a user-friendly label. */
export function formatRelationType(type: string): string {
	return RELATION_TYPE_LABELS[type] ?? type;
}

/** Escape a string for safe interpolation into an HTML string. ECharts renders a
 * tooltip `formatter`'s return value as HTML (`innerHTML`), so any catalog-sourced
 * text spliced into one — anime/media titles, genre/studio names — must be escaped,
 * since Svelte's auto-escaping doesn't reach inside these hand-built strings. */
export function escapeHtml(s: string): string {
	return s
		.replace(/&/g, '&amp;')
		.replace(/</g, '&lt;')
		.replace(/>/g, '&gt;')
		.replace(/"/g, '&quot;')
		.replace(/'/g, '&#39;');
}

const MEDIA_TYPE_LABELS: Record<string, string> = {
	TVSpecial: 'TV Special',
};

/** Formats a raw media_type value to a user-friendly label. */
export function formatMediaType(type: string): string {
	return MEDIA_TYPE_LABELS[type] ?? type;
}

/** "1 ep" / "24 eps" — the pluralization every episode-count display shares. */
export function formatEpisodeCount(episodes: number): string {
	return `${episodes} ep${episodes === 1 ? '' : 's'}`;
}

/** "5/24 eps" — watched-of-total, dropping the denominator when the catalog total is
 *  unknown (a still-airing show). */
export function episodesWatchedLabel(watched: number, total: number | null): string {
	return total ? `${watched}/${total} eps` : formatEpisodeCount(watched);
}

/** Formats a raw watch_status value to its user-facing label. */
export function watchStatusLabel(status: WatchStatus): string {
	return WATCH_STATUS_OPTIONS.find((o) => o.value === status)?.label ?? status;
}

export const JOB_KIND_LABELS: Record<JobKind, string> = {
	user_scrape: 'User scrape',
	update_sweep: 'Update sweep',
	seasonal_sweep: 'Seasonal sweep',
	upcoming_sweep: 'Upcoming sweep',
	backup: 'Backup',
	restore: 'Restore',
	galaxy_rebuild: 'Galaxy rebuild',
	recommender_refresh: 'Recommender refresh',
};

/** The kinds served by `seasonal_sweep_dispatcher` — defined by that shared origin
 * rather than by either thing the Jobs Log does with it, because it answers BOTH:
 * they enqueue parented system children (so the row gets an expander chevron) AND
 * they emit one common `result_summary` shape (so one branch formats both). Naming it
 * for only the first would leave the second reading as a coincidence, and a future
 * kind that parents children WITHOUT season counters would render zeroed season counters.
 * Backend allows `?parent_uuid=` for any kind — this is purely a frontend guard. */
export const SEASON_SWEEP_KINDS: ReadonlySet<JobKind> = new Set<JobKind>([
	'seasonal_sweep',
	'upcoming_sweep',
]);

/** Where a *succeeded* job of each kind navigates when its bell row is clicked.
 * Per-kind static metadata (kept here next to JOB_KIND_LABELS rather than as an
 * if-ladder in JobBell); a kind absent from the map has no clickable target. */
export const JOB_SUCCESS_HREF: Partial<Record<JobKind, string>> = {
	user_scrape: '/library/add',
	backup: '/admin?tab=backups',
};

/** Formats a JobKind enum value to a user-friendly label. Accepts string
 * so callers can pass raw backend values without a guard; unknown values
 * fall through unchanged. */
export function formatJobKind(kind: JobKind | string): string {
	return JOB_KIND_LABELS[kind as JobKind] ?? kind;
}

/**
 * Format a number with commas for thousands, while preserving decimals.
 * Examples:
 *  1234242    -> "1,234,242"
 *  1234.12    -> "1,234.12"
 */
export function formatNumber(value: number | string): string {
	const [intPart, decimalPart] = value.toString().split('.');
	const formattedInt = Number(intPart).toLocaleString('en-US');
	return decimalPart ? `${formattedInt}.${decimalPart}` : formattedInt;
}

const compactNumber = new Intl.NumberFormat('en-US', { notation: 'compact' });

/** A count at a glance: 1159220 -> "1.2M", 763827 -> "764K". */
export function formatCompactNumber(value: number): string {
	return compactNumber.format(value);
}

/**
 * Convert seconds into a readable duration string: "1d 4h 12m 33s"
 */
export function formatDuration(seconds: number): string {
	if (seconds <= 0) return '0s';

	const days = Math.floor(seconds / (3600 * 24));
	const hours = Math.floor((seconds % (3600 * 24)) / 3600);
	const minutes = Math.floor((seconds % 3600) / 60);
	const secs = seconds % 60;

	const parts = [];
	if (days) parts.push(`${days}d`);
	if (hours) parts.push(`${hours}h`);
	if (minutes) parts.push(`${minutes}m`);
	if (secs || parts.length === 0) parts.push(`${secs}s`);

	return parts.join(' ');
}

/**
 * Compact duration for tight spaces (e.g. axis ticks): the most-significant non-zero
 * unit plus up to `maxUnits-1` following units, with trailing zero units trimmed.
 * Unlike formatDuration it takes a CONTIGUOUS run of units rather than skipping zero
 * ones, so e.g. 1d 0h 1m reads "1d" (not a misleading "1d 1m") and adjacent ticks stay
 * on a consistent scale.
 */
export function formatDurationCompact(seconds: number, maxUnits = 2): string {
	if (seconds <= 0) return '0s';
	const units: [number, string][] = [
		[Math.floor(seconds / 86400), 'd'],
		[Math.floor((seconds % 86400) / 3600), 'h'],
		[Math.floor((seconds % 3600) / 60), 'm'],
		[Math.floor(seconds % 60), 's'],
	];
	const first = units.findIndex(([v]) => v > 0);
	if (first === -1) return '0s';
	const parts = units.slice(first, first + maxUnits);
	while (parts.length > 1 && parts[parts.length - 1][0] === 0) parts.pop();
	return parts.map(([v, u]) => `${v}${u}`).join(' ');
}

/**
 * Wall-clock duration between started_at and finished_at, or
 * started_at → `now` if the job is still running. Returns '—' for
 * never-started rows so callers don't need their own null guard.
 */
export function formatJobDuration(
	started_at: string | null, finished_at: string | null, now: number,
): string {
	if (!started_at) return '—';
	const start = new Date(started_at).getTime();
	const end = finished_at ? new Date(finished_at).getTime() : now;
	return formatDuration(Math.max(0, Math.floor((end - start) / 1000)));
}

/**
 * Subset of update_sweep `dynamic` fields that churn nightly on
 * popular anime — split out from the rest of the dynamic bucket on
 * the admin detail page so vote-count noise doesn't drown the
 * genuinely-interesting volatile fields (episodes, airing_status,
 * aired_to). Single source of truth so MediaChangeCard's tone
 * classifier and the page's filter chip stay in sync.
 */
const RATING_FIELD_NAMES = new Set(['score', 'scored_by']);

export function isRatingField(field: string): boolean {
	return RATING_FIELD_NAMES.has(field);
}

/**
 * Share of `value` over `total` as a percentage (0–100). Returns 0
 * when `total` is 0. Callers that need to distinguish "no data" from
 * "0%" should gate on `total > 0` themselves before calling — the
 * helper deliberately doesn't conflate the two via a nullable return.
 */
export function percentOf(value: number, total: number): number {
	return total > 0 ? (value / total) * 100 : 0;
}

/**
 * Format anime season name and year into a display string.
 * Returns null if either part is missing.
 */
export function formatSeason(name: string | null, year: number | null): string | null {
	if (name && year) return `${name} ${year}`;
	return null;
}

/**
 * Format a season range string from start and end seasons.
 * Returns the single season if they are the same or end is null.
 * Non-breaking inside each season and before the dash, so a range that wraps breaks
 * after the dash ("Fall 2020 -" / "Winter 2026"), never inside a season.
 */
export function formatSeasonRange(start: string | null, end: string | null): string | null {
	if (!start) return null;
	if (!end || end === start) return start;
	const glued = (season: string) => season.replaceAll(' ', '\u00a0');
	return `${glued(start)}\u00a0- ${glued(end)}`;
}

/** True when start/end describe a genuine multi-season run, not one season repeated —
 *  i.e. when `formatSeasonRange` renders two seasons rather than one. Layout hangs off this
 *  (a range plus the length facts overflows one line), so it lives beside the formatter it
 *  has to agree with. */
export function isSeasonRange(start: string | null, end: string | null): boolean {
	return !!start && !!end && start !== end;
}

/** The airing status as two claims rather than one string: the status itself,
 *  and a qualifier on it. Separate so a caller can place them independently. */
export interface AiringStatusParts {
	/** The status, carrying its end date when one applies. */
	main: string;
	/** Announced content beyond what is airing, or null. */
	upcoming: string | null;
}

export function airingStatusParts(
	status: string,
	hasUpcoming: boolean,
	until?: string | null,
): AiringStatusParts {
	if (status === 'Not yet aired') return { main: status, upcoming: null };
	if (status === 'Finished Airing') {
		return { main: hasUpcoming ? 'upcoming content' : status, upcoming: null };
	}
	// `until` qualifies "Currently Airing", so it belongs beside it — "Currently
	// Airing until Sep 19 + upcoming content", never trailing the suffix, which
	// would read as though the upcoming content ends on that date. Returning
	// early above is also what keeps the date off finished and unaired titles,
	// where MAL's padded partial dates make a day-precision render a lie.
	const main = until ? `${status} until ${formatAirDate(until)}` : status;
	return { main, upcoming: hasUpcoming ? '+ upcoming content' : null };
}

/** The single-line form, for every surface that renders the status as one string. */
export function formatAiringStatus(
	status: string,
	hasUpcoming: boolean,
	until?: string | null,
): string {
	const { main, upcoming } = airingStatusParts(status, hasUpcoming, until);
	return upcoming ? `${main} ${upcoming}` : main;
}

/**
 * Strip MAL attribution tags from description text:
 *   - "[Written by MAL Rewrite]"
 *   - trailing "(Source: ANN)" / "[Source: Wikipedia]" / etc.
 */
export function cleanDescription(text: string): string {
	return text
		.replace(/\s*\[Written by MAL Rewrite\]\s*/g, '')
		.replace(/\s*[\(\[]\s*Source\s*:[^\)\]]*[\)\]]\s*$/i, '')
		.trim();
}

// Built once, as SHORT_DATE below is: a tile list formats an air date per card.
const AIR_DAY = new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', month: 'short', day: 'numeric' });
const AIR_DAY_YEAR = new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', month: 'short', day: 'numeric', year: 'numeric' });
const AIR_MONTH = new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', month: 'short', year: 'numeric' });

/**
 * Render a bare `YYYY-MM-DD` the API sends as a calendar date.
 *
 * Built from the numeric parts and read back at `timeZone: 'UTC'`, so no viewer's
 * zone can shift it.
 *
 * The year is dropped when it matches the current one — a show airing now almost
 * always ends inside it, and "until Sep 21" is the shorter read.
 *
 * Keeps a 1st's day, though MAL may have padded it: an airing end date may still move.
 * A past date takes `formatPaddedAirDate`.
 */
export function formatAirDate(ymd: string, now: Date = new Date()): string {
	const [year, month, day] = ymd.split('-').map(Number);
	// Range-checked because `Date.UTC` rolls over rather than rejecting — month 13
	// would silently render as the following January.
	if (!year || !month || !day || month > 12 || day > 31) return ymd;
	return (year === now.getFullYear() ? AIR_DAY : AIR_DAY_YEAR).format(new Date(Date.UTC(year, month - 1, day)));
}

/** A past air date at no more precision than a padded MAL date has (docs/features/scraping.md):
 * a 1st shows month and year only — a January 1st too, as a bare year says too little. */
export function formatPaddedAirDate(ymd: string, now: Date = new Date()): string {
	const [year, month, day] = ymd.split('-').map(Number);
	if (day !== 1 || !year || !month || month > 12) return formatAirDate(ymd, now);
	return AIR_MONTH.format(new Date(Date.UTC(year, month - 1, 1)));
}

// One formatter, built once: `toLocaleDateString` with options builds a new one per call,
// which a list of hundreds of dates pays for every row.
const SHORT_DATE = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', year: 'numeric' });

export function formatShortDate(iso: string): string {
	return SHORT_DATE.format(new Date(iso));
}

/** "Oct 10": a timestamp's day without its year, for a list ordered by that date,
 *  whose order already says which year each falls in. */
export function formatMonthDay(iso: string): string {
	return new Date(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
}

export function formatShortDateTime(iso: string): string {
	return new Date(iso).toLocaleString('en-US', {
		month: 'short',
		day: 'numeric',
		year: 'numeric',
		hour: '2-digit',
		minute: '2-digit',
	});
}

export function formatBytes(bytes: number): string {
	if (bytes < 1024) return `${bytes} B`;
	if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
	if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
	return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

/**
 * Clamp a score to [0, 10] and round to the nearest step.
 * Examples (step=0.5): 6.6 -> 6.5, 9.656 -> 9.5, -1 -> 0, 15 -> 10, 7.25 -> 7.5
 * Examples (step=1):   6.6 -> 7, 9.3 -> 9, 0.4 -> 0
 */
export function clampAndSnapScore(val: number, step: number): number {
	const clamped = Math.min(10, Math.max(0, val));
	// Round to 2 dp (the finest rating step is 0.01) so step-division noise like
	// 535 * 0.01 = 5.3500000000000005 never reaches a saved rating in the first place.
	return roundScore(Math.round(clamped / step) * step);
}

/**
 * Number of decimal places in a number.
 * Examples: 0.5 -> 1, 0.25 -> 2, 0.1 -> 1, 0.01 -> 2, 1 -> 0, 6.25 -> 2
 */
export function decimalPlaces(value: number): number {
	const str = value.toString();
	const dot = str.indexOf('.');
	return dot === -1 ? 0 : str.length - dot - 1;
}

/**
 * Format a number to have a fixed number of digits after the decimal point.
 * Pads with trailing zeros or rounds as needed.
 *
 * Examples:
 *  formatDecimalDigits(5, 2)        -> "5.00"
 *  formatDecimalDigits(3.14159, 2)  -> "3.14"
 *  formatDecimalDigits(7.8, 4)      -> "7.8000"
 */
export function formatDecimalDigits(value: number, digits: number): string {
	return value.toFixed(digits);
}

/**
 * Round a 0–10 rating to the finest rating step (0.01 → 2 dp), shedding float-arithmetic
 * noise like 535 * 0.01 = 5.3500000000000005. The single guard behind both formatScore and
 * any value-derived decimal count — measure precision off `decimalPlaces(roundScore(r))`, never
 * the raw stored float, or one noisy legacy rating reports 16 decimals and blows out the display.
 */
export function roundScore(value: number): number {
	return Math.round(value * 100) / 100;
}

/**
 * Format a 0–10 rating for display. Rounds to the finest rating step (0.01 → 2 dp)
 * first to shed float-arithmetic noise (7.890000000000001 → "7.89"), then shows only
 * the decimals that remain so whole/half scores stay clean (8.5 → "8.5", 10 → "10").
 */
export function formatScore(value: number): string {
	// The step-agnostic case of the step-aware rule below (step 1 → no decimal floor).
	return formatScoreWithStep(value, 1);
}

/**
 * Format a 0–10 rating at a precision that honours the user's rating-step setting:
 * at least the step's own decimals (so a 0.5-step user reads "8.0", not "8"), and
 * more when the value itself needs them (a finer legacy rating like 4.25 keeps its
 * 2 dp instead of rounding to "4.3"). This is the step-aware display rule used across
 * the ratings list/table and the anime detail page — extracted here so the charts and
 * those pages share one implementation. `ratingStep` is the numeric step (0.5/0.25/0.1/0.01).
 */
export function formatScoreWithStep(value: number, ratingStep: number): string {
	const rounded = roundScore(value);
	return formatDecimalDigits(rounded, Math.max(decimalPlaces(ratingStep), decimalPlaces(rounded)));
}

/**
 * Resolve the display title based on user's name language preference: the name in that
 * language when it is set and not empty, else the romaji title — Japanese never falls
 * back to English. `search_filters.display_title` is the SQL twin the title sort orders by.
 */
export function resolveTitle(
	title: string,
	nameEng: string | null | undefined,
	nameJap: string | null | undefined,
	language: 'english' | 'japanese' | 'romaji'
): string {
	if (language === 'japanese' && nameJap) return nameJap;
	if (language === 'english' && nameEng) return nameEng;
	// Fallback: romaji title (always present) is the universal fallback
	return title;
}

/**
 * Get subtitle titles for the hero card — the names NOT used as the main heading.
 * Returns up to 2 subtitle strings, skipping duplicates and the main title.
 */
export function resolveSubtitles(
	title: string,
	nameEng: string | null | undefined,
	nameJap: string | null | undefined,
	language: 'english' | 'japanese' | 'romaji'
): string[] {
	const main = resolveTitle(title, nameEng, nameJap, language);
	const candidates: string[] = [];

	// Add the other two name variants (not the selected language)
	if (language !== 'english' && nameEng && nameEng !== main) candidates.push(nameEng);
	if (language !== 'romaji' && title !== main) candidates.push(title);
	if (language !== 'japanese' && nameJap && nameJap !== main && !candidates.includes(nameJap)) candidates.push(nameJap);

	return candidates;
}
