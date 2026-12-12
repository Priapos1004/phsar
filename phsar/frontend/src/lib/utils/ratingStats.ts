// Pure, client-side statistics derived from the single GET /ratings/scores fetch.
// Every function here is total (empty input → [] / { ok: false }) and free of
// Svelte/DOM so the whole module is unit-testable. The /ratings page derives the
// anime-level list AND every statistics chart from these — no per-user backend
// stats endpoint, no scipy (the regression + correlation are closed-form below).

import { RATING_ATTRIBUTE_OPTIONS, isAttrRated, getRatingAttr, type RatingScoreItem, type WatchStatus } from '#lib/types/api.ts';
import { formatRelationType, formatSeason } from '#lib/utils/formatString.ts';
import { MAIN_RELATIONS } from '#lib/utils/relations.ts';

/** Display + match key for a media's season, e.g. "Spring 2021"; null when undated. */
export function seasonLabel(it: RatingScoreItem): string | null {
	return formatSeason(it.anime_season_name, it.anime_season_year);
}

type NameLanguage = 'english' | 'japanese' | 'romaji';

// ── Anime-level rollup ──────────────────────────────────────────────────────
// Ratings are per-media; an anime can have several rated media (seasons, movies,
// OVAs). The list view shows one row per anime.

export interface AnimeRatingRow {
	anime_uuid: string;
	/** Set in the MEDIA grain (one row per rated media) — the list card/table
	 * then links to the media detail page and keys on this. Absent in the anime
	 * grain (one aggregated row per anime). */
	media_uuid?: string;
	/** The uuid this row's detail page is keyed by — `media_uuid` at media grain,
	 *  `anime_uuid` at anime grain. Stated once here rather than re-derived at each
	 *  card, row and `{#each}` key; mirrors `WatchlistRow.detailUuid`. */
	detailUuid: string;
	title: string;
	name_eng: string | null;
	name_jap: string | null;
	cover_image: string | null;
	/** Mean of this anime's rated-media scores (simple mean — every rated media weighs equally). */
	userScore: number;
	/** Mean of the rated media's non-null MAL scores, else null. */
	malScore: number | null;
	/** userScore − malScore (how far above/below MAL you rate it), else null. */
	malDelta: number | null;
	/** Sum of MAL vote counts across the rated media (a confidence proxy for the row). */
	scoredBy: number;
	/** Union of the rated media's genres (first-seen order). */
	genres: string[];
	/** Distinct watch statuses present across the rated media. */
	statuses: WatchStatus[];
	/** Priority-collapsed status flag for the card badge (dropped > on_hold > completed→null). */
	statusBadge: 'dropped' | 'on_hold' | null;
	ratedMediaCount: number;
	/** Rated-media counts split into the main story (main + alternative_version
	 * retellings) vs everything else (side stories, summaries). */
	mainCount: number;
	sideCount: number;
	/** Media grain only: the single media's formatted relation type ("Main story",
	 * "Side story", …) shown in place of the main/side count. null in the anime grain
	 * (which shows the mainCount/sideCount breakdown instead). Mirrors WatchlistRow. */
	relationLabel: string | null;
	/** Most recent modified_at across the rated media (drives the "date rated" sort). */
	modifiedAt: string;
}

function mean(nums: number[]): number {
	return nums.length ? nums.reduce((a, b) => a + b, 0) / nums.length : 0;
}

export function groupByAnime(items: RatingScoreItem[]): AnimeRatingRow[] {
	const groups = new Map<string, RatingScoreItem[]>();
	for (const it of items) {
		const g = groups.get(it.anime_uuid);
		if (g) g.push(it);
		else groups.set(it.anime_uuid, [it]);
	}

	const rows: AnimeRatingRow[] = [];
	for (const [anime_uuid, members] of groups) {
		const userScore = mean(members.map((m) => m.rating));
		const malScores = members.map((m) => m.mal_score).filter((s): s is number => s != null);
		const malScore = malScores.length ? mean(malScores) : null;

		// Genre union, first-seen order preserved.
		const genres: string[] = [];
		const seenGenre = new Set<string>();
		for (const m of members) {
			for (const g of m.genres) {
				if (!seenGenre.has(g)) {
					seenGenre.add(g);
					genres.push(g);
				}
			}
		}

		const statuses = [...new Set(members.map((m) => m.watch_status))];
		const statusBadge: 'dropped' | 'on_hold' | null = statuses.includes('dropped')
			? 'dropped'
			: statuses.includes('on_hold')
				? 'on_hold'
				: null;

		const mainCount = members.filter((m) => MAIN_RELATIONS.has(m.relation_type)).length;

		// Anime cover, falling back to the first member's media cover when absent.
		const cover_image =
			members.find((m) => m.anime_cover_image)?.anime_cover_image ??
			members.find((m) => m.media_cover_image)?.media_cover_image ??
			null;

		const first = members[0];
		rows.push({
			anime_uuid,
			detailUuid: anime_uuid,
			title: first.anime_title,
			name_eng: first.anime_name_eng,
			name_jap: first.anime_name_jap,
			cover_image,
			userScore,
			malScore,
			malDelta: malScore != null ? userScore - malScore : null,
			scoredBy: members.reduce((a, m) => a + m.scored_by, 0),
			genres,
			statuses,
			statusBadge,
			ratedMediaCount: members.length,
			mainCount,
			sideCount: members.length - mainCount,
			relationLabel: null,
			modifiedAt: members.reduce((a, m) => (m.modified_at > a ? m.modified_at : a), first.modified_at),
		});
	}
	return rows;
}

/** Media grain: one row per rated media (not aggregated by anime). Same row
 * shape as `groupByAnime` so the grid/table/card render both unchanged — the
 * `media_uuid` marks it as a media row (grain-aware detail link + list key). */
export function toMediaRows(items: RatingScoreItem[]): AnimeRatingRow[] {
	return items.map((m) => {
		const isMain = MAIN_RELATIONS.has(m.relation_type);
		const statusBadge: 'dropped' | 'on_hold' | null =
			m.watch_status === 'dropped' ? 'dropped' : m.watch_status === 'on_hold' ? 'on_hold' : null;
		return {
			anime_uuid: m.anime_uuid,
			media_uuid: m.media_uuid,
			detailUuid: m.media_uuid,
			title: m.media_title,
			name_eng: m.media_name_eng,
			name_jap: m.media_name_jap,
			cover_image: m.media_cover_image ?? m.anime_cover_image,
			userScore: m.rating,
			malScore: m.mal_score,
			malDelta: m.mal_score != null ? m.rating - m.mal_score : null,
			scoredBy: m.scored_by,
			genres: m.genres,
			statuses: [m.watch_status],
			statusBadge,
			ratedMediaCount: 1,
			mainCount: isMain ? 1 : 0,
			sideCount: isMain ? 0 : 1,
			relationLabel: formatRelationType(m.relation_type),
			modifiedAt: m.modified_at,
		};
	});
}

// ── List filtering / sorting / banding ──────────────────────────────────────

export interface RatingFilters {
	genres: string[];
	genreMode: 'any' | 'all';
	ageRatings: number[]; // any-match against age_rating_numeric; [] = no age filter
	seasons: string[]; // any-match against the media's "Spring 2021" season; [] = no filter
}

/** Filter the per-media items BEFORE grouping (genre + age + season act per media;
 * the filters AND together, so an anime survives if it has ≥1 media matching all). */
export function filterItems(items: RatingScoreItem[], f: RatingFilters): RatingScoreItem[] {
	if (!f.genres.length && !f.ageRatings.length && !f.seasons.length) return items;
	return items.filter((it) => {
		if (f.genres.length) {
			const has = (g: string) => it.genres.includes(g);
			if (f.genreMode === 'all' ? !f.genres.every(has) : !f.genres.some(has)) return false;
		}
		if (f.ageRatings.length && (it.age_rating_numeric == null || !f.ageRatings.includes(it.age_rating_numeric)))
			return false;
		if (f.seasons.length) {
			const s = seasonLabel(it);
			if (s == null || !f.seasons.includes(s)) return false;
		}
		return true;
	});
}

export type SortKey = 'score' | 'title' | 'date' | 'mal' | 'malDelta' | 'status';

function titleOf(r: AnimeRatingRow, lang: NameLanguage): string {
	if (lang === 'japanese' && r.name_jap) return r.name_jap;
	if (lang === 'english' && r.name_eng) return r.name_eng;
	return r.title;
}

// Ascending status order: dropped < on hold < completed.
function statusRank(r: AnimeRatingRow): number {
	return r.statusBadge === 'dropped' ? 0 : r.statusBadge === 'on_hold' ? 1 : 2;
}

// Compare two nullable numbers for a sortable column: real values follow `dir`,
// and nulls always sort to the END regardless of direction. Returns a final,
// direction-applied result — callers must NOT re-apply the sort sign to it (doing
// so double-signs the null sentinels and scatters nulls through the column).
function cmpNullable(a: number | null, b: number | null, dir: 'asc' | 'desc'): number {
	if (a == null && b == null) return 0;
	if (a == null) return 1; // nulls last
	if (b == null) return -1; // nulls last
	return dir === 'asc' ? a - b : b - a;
}

export function sortAnimeRows(
	rows: AnimeRatingRow[],
	key: SortKey,
	dir: 'asc' | 'desc',
	nameLanguage: NameLanguage,
): AnimeRatingRow[] {
	const sign = dir === 'asc' ? 1 : -1;
	// Each branch returns a fully direction-applied comparison. The nullable MAL
	// columns own their direction inside cmpNullable (so nulls stay last whichever
	// way the real values go) and are NOT multiplied by `sign`; the others are.
	const cmp = (a: AnimeRatingRow, b: AnimeRatingRow): number => {
		switch (key) {
			case 'title':
				return sign * titleOf(a, nameLanguage).localeCompare(titleOf(b, nameLanguage));
			case 'date':
				return sign * (a.modifiedAt < b.modifiedAt ? -1 : a.modifiedAt > b.modifiedAt ? 1 : 0);
			case 'status':
				return sign * (statusRank(a) - statusRank(b));
			case 'mal':
				return cmpNullable(a.malScore, b.malScore, dir);
			case 'malDelta':
				return cmpNullable(a.malDelta, b.malDelta, dir);
			case 'score':
			default:
				return sign * (a.userScore - b.userScore);
		}
	};
	// Stable title tiebreak so equal primary keys read predictably.
	return [...rows].sort((a, b) => {
		const primary = cmp(a, b);
		if (primary !== 0) return primary;
		return titleOf(a, nameLanguage).localeCompare(titleOf(b, nameLanguage));
	});
}

export interface ScoreBand {
	band: number; // floor of the score (10, 9, …)
	word: string; // qualitative label ("Great") — view composes its own header
	rows: AnimeRatingRow[];
}

const BAND_WORD: Record<number, string> = {
	10: 'Masterpiece',
	9: 'Great',
	8: 'Very good',
	7: 'Good',
	6: 'Solid',
	5: 'Worthwhile', // lowest score still worth recommending
	4: 'Mixed',
	3: 'Bad',
	2: 'Awful',
	1: 'Terrible',
	0: 'Unwatchable',
};

/** Group anime rows into integer-score bands, highest first, omitting empty bands.
 * `rows` should already be in the desired within-band order (the caller sorts). */
export function toScoreBands(rows: AnimeRatingRow[]): ScoreBand[] {
	const buckets = new Map<number, AnimeRatingRow[]>();
	for (const r of rows) {
		const band = Math.min(10, Math.max(0, Math.floor(r.userScore)));
		const b = buckets.get(band);
		if (b) b.push(r);
		else buckets.set(band, [r]);
	}
	return [...buckets.keys()]
		.sort((a, b) => b - a)
		.map((band) => ({ band, word: BAND_WORD[band] ?? '', rows: buckets.get(band)! }));
}

// ── Score distribution ──────────────────────────────────────────────────────

export interface HistogramBucket {
	center: number;
	count: number;
	main: number; // count split by relation type (main = main + alternative_version)
	side: number;
}

// Fixed 0.5-wide buckets across the 0–10 scale: a finer width (0.1/0.25) would blow
// past a legible bar count for any wide-spread library, so 0.5 is what shows in
// practice — we just always use it. 0.5 → 1-decimal axis labels.
export const SCORE_HISTOGRAM_WIDTH = 0.5;

/**
 * Histogram of raw per-media scores in fixed 0.5-wide buckets. Buckets are disjoint and
 * upper-inclusive: a score on a boundary (e.g. 4.75) snaps DOWN to the lower bucket (center
 * 4.5 covers 4.26–4.75, center 5.0 covers 4.76–5.25), so no score is ambiguous between two
 * bars. Buckets are contiguous (empty ones filled with 0) so the x-axis stays evenly spaced
 * and gaps read as gaps — never collapsing two distinct scores into one bar.
 */
export function scoreHistogram(items: RatingScoreItem[]): HistogramBucket[] {
	if (!items.length) return [];
	const w = SCORE_HISTOGRAM_WIDTH;
	// Round-half-DOWN so the boundary belongs to the lower bucket (upper-inclusive). Boundaries
	// are odd multiples of 0.25 — exact in float — so the ceil(... - 0.5) is stable.
	const snap = (v: number) => Math.ceil(v / w - 0.5) * w;
	// Single pass for the range — avoids a throwaway array + Math.min/max(...spread),
	// which has a call-stack ceiling on large libraries.
	let lo = Infinity;
	let hi = -Infinity;
	for (const it of items) {
		if (it.rating < lo) lo = it.rating;
		if (it.rating > hi) hi = it.rating;
	}
	const loCenter = snap(lo);
	const steps = Math.round((snap(hi) - loCenter) / w);
	const buckets: HistogramBucket[] = Array.from({ length: steps + 1 }, (_, i) => ({
		center: Math.round((loCenter + i * w) * 100) / 100,
		count: 0,
		main: 0,
		side: 0,
	}));
	for (const it of items) {
		const b = buckets[Math.round((snap(it.rating) - loCenter) / w)];
		b.count++;
		if (MAIN_RELATIONS.has(it.relation_type)) b.main++;
		else b.side++;
	}
	return buckets;
}

// ── You vs MAL alignment ─────────────────────────────────────────────────────

export interface AlignmentPoint {
	x: number; // MAL score
	y: number; // user rating
	w: number; // confidence weight = log10(scored_by + 1)
	mediaUuid: string; // → media detail page on click
	// Raw title fields so the consumer can resolve to the user's name language.
	title: string;
	nameEng: string | null;
	nameJap: string | null;
}

/** Per-media points (only media with a MAL score). Weight = log10(scored_by + 1),
 * the shared confidence weight used across search ranking. */
export function alignmentPoints(items: RatingScoreItem[]): AlignmentPoint[] {
	return items
		.filter((it) => it.mal_score != null)
		.map((it) => ({
			x: it.mal_score as number,
			y: it.rating,
			w: Math.log10(Math.max(0, it.scored_by ?? 0) + 1),
			mediaUuid: it.media_uuid,
			title: it.media_title,
			nameEng: it.media_name_eng,
			nameJap: it.media_name_jap,
		}));
}

export interface WeightedFit {
	slope: number;
	intercept: number;
	r2: number;
	n: number;
	ok: boolean;
}

/** Weighted least-squares fit y ≈ slope·x + intercept with weights w.
 * Closed form: a = Sxy/Sxx, b = ȳ − a·x̄, R² = Sxy²/(Sxx·Syy).
 * ok=false when n<2, all weights 0, or x/y has zero (weighted) variance. */
export function weightedLinearFit(pts: { x: number; y: number; w: number }[]): WeightedFit {
	const fail: WeightedFit = { slope: 0, intercept: 0, r2: 0, n: pts.length, ok: false };
	if (pts.length < 2) return fail;
	const W = pts.reduce((a, p) => a + p.w, 0);
	if (W <= 0) return fail;
	const xbar = pts.reduce((a, p) => a + p.w * p.x, 0) / W;
	const ybar = pts.reduce((a, p) => a + p.w * p.y, 0) / W;
	let Sxx = 0;
	let Syy = 0;
	let Sxy = 0;
	for (const p of pts) {
		const dx = p.x - xbar;
		const dy = p.y - ybar;
		Sxx += p.w * dx * dx;
		Syy += p.w * dy * dy;
		Sxy += p.w * dx * dy;
	}
	if (Sxx === 0 || Syy === 0) return fail;
	const slope = Sxy / Sxx;
	const intercept = ybar - slope * xbar;
	const r2 = (Sxy * Sxy) / (Sxx * Syy);
	return { slope, intercept, r2, n: pts.length, ok: true };
}

export interface SpearmanResult {
	rho: number;
	n: number;
	ok: boolean;
}

/** Average ranks (1-based), ties share the mean of their rank positions. */
function averageRanks(values: number[]): number[] {
	const idx = values.map((v, i) => ({ v, i })).sort((a, b) => a.v - b.v);
	const ranks = new Array<number>(values.length);
	let i = 0;
	while (i < idx.length) {
		let j = i;
		while (j + 1 < idx.length && idx[j + 1].v === idx[i].v) j++;
		const avg = (i + j) / 2 + 1; // positions i..j → mean rank (1-based)
		for (let k = i; k <= j; k++) ranks[idx[k].i] = avg;
		i = j + 1;
	}
	return ranks;
}

/** Spearman rank correlation (monotonicity), = Pearson on average-ranks.
 * Unweighted by design — it's a rank correlation; the confidence weighting is
 * for the scatter/regression display only. ok=false on n<3 or zero rank variance. */
export function spearman(pairs: { x: number; y: number }[]): SpearmanResult {
	const fail: SpearmanResult = { rho: 0, n: pairs.length, ok: false };
	if (pairs.length < 3) return fail;
	const rx = averageRanks(pairs.map((p) => p.x));
	const ry = averageRanks(pairs.map((p) => p.y));
	const n = pairs.length;
	const mx = rx.reduce((a, b) => a + b, 0) / n;
	const my = ry.reduce((a, b) => a + b, 0) / n;
	let sxy = 0;
	let sxx = 0;
	let syy = 0;
	for (let i = 0; i < n; i++) {
		const dx = rx[i] - mx;
		const dy = ry[i] - my;
		sxy += dx * dy;
		sxx += dx * dx;
		syy += dy * dy;
	}
	if (sxx === 0 || syy === 0) return fail;
	return { rho: sxy / Math.sqrt(sxx * syy), n, ok: true };
}

// ── Categorical breakdowns (one implementation, keyed on the bucketing dim) ──

export type TagDim = 'genres' | 'sources' | 'studios' | 'seasons' | 'ageRatings';

/** How each dim reads its bucket keys off a rating. Genres/studios are already
 * many-per-media; source, season and age rating are scalar, so they yield a one-element
 * list (or none when the media carries no value — a null must be SKIPPED, not
 * bucketed as its own "unknown" tag).
 *
 * The key is deliberately the RAW filter value ("17", not "R-17+") — the chart's
 * click-through writes it straight into `ratingsFilter`, and going the other way
 * (display label → filter value) would need a reverse lookup that silently breaks
 * the moment a label is reworded. Display formatting is the caller's job. */
const TAG_DIM_KEYS: Record<TagDim, (it: RatingScoreItem) => string[]> = {
	genres: (it) => it.genres,
	sources: (it) => (it.original_source == null ? [] : [it.original_source]),
	studios: (it) => it.studios,
	seasons: (it) => {
		const s = seasonLabel(it);
		return s == null ? [] : [s];
	},
	ageRatings: (it) => (it.age_rating_numeric == null ? [] : [String(it.age_rating_numeric)]),
};

export interface TagMetric {
	tag: string;
	avg: number; // mean rating across the rated media carrying the tag
	count: number; // distinct rated ANIME carrying the tag (not media — a 5-season show counts once)
	watchSeconds: number; // total watch time across those media (media grain)
	weighted: number; // composite, normalized so the strongest tag = 1
}

/** Collect (tag → rating[]) once. */
function bucketByTag(items: RatingScoreItem[], dim: TagDim): Map<string, RatingScoreItem[]> {
	const map = new Map<string, RatingScoreItem[]>();
	const keysOf = TAG_DIM_KEYS[dim];
	for (const it of items) {
		for (const tag of keysOf(it)) {
			const b = map.get(tag);
			if (b) b.push(it);
			else map.set(tag, [it]);
		}
	}
	return map;
}

/** Per-bucket metrics for one `TagDim` in one pass: avg rating, count, total watch
 * time, and a composite `weighted` score. The composite blends quality, volume and
 * watch time — `avg × log10(count+1) × (1 + log10(hours+1))` — then divides by the
 * strongest tag so the best is 1 and the rest scale below it (the same log-damping
 * idea as the MAL confidence weight, extended with watch time; the `1 +` keeps a tag
 * with no episode/duration data from zeroing out). Unsorted — the caller picks the
 * metric to sort + slice by. */
export function tagMetrics(items: RatingScoreItem[], dim: TagDim): TagMetric[] {
	const rows = [...bucketByTag(items, dim).entries()].map(([tag, rs]) => {
		const avg = mean(rs.map((r) => r.rating));
		const count = new Set(rs.map((r) => r.anime_uuid)).size; // distinct shows, not per-season media
		// watchedSeconds is already finite + non-negative per item, so a stray catalog row
		// can't drive the log10 below 0 or poison every tag via the maxRaw divide.
		const watchSeconds = rs.reduce((s, r) => s + watchedSeconds(r), 0);
		const raw = avg * Math.log10(count + 1) * (1 + Math.log10(watchSeconds / 3600 + 1));
		return { tag, avg, count, watchSeconds, raw };
	});
	const maxRaw = rows.reduce((m, r) => Math.max(m, r.raw), 0) || 1;
	return rows.map(({ raw, ...r }) => ({ ...r, weighted: raw / maxRaw }));
}

// ── Attribute analysis ───────────────────────────────────────────────────────
// Averaging ordinal/nominal attributes (the old radar/bars) isn't meaningful, so
// instead we measure how each attribute RELATES to the score.

// Quality scales: the dimensions where "higher = better" is meaningful (these match the
// attribute radar), analyzed by rank correlation — "does rating this higher go with scoring
// the title higher?". Only these get a ρ; a correlation only makes sense when there's a
// quality direction.
export const QUALITY_SCALE_KEYS = [
	'animation_quality',
	'story_quality',
	'character_depth',
	'dialogue_quality',
	'ending_quality',
] as const;
// Everything else is shown as per-choice averages, not a correlation — either genuinely
// nominal (watched_format, ending_type) or ordered-but-no-quality-direction (pace, fan_service,
// originality, 3D amount). No option is inherently "better", and a single ρ would hide a peaked
// preference (e.g. you might score MILD fan service highest, not none or lots).
export const PER_CHOICE_KEYS = ['pace', 'fan_service', 'originality', 'has_3d_animation', 'watched_format', 'ending_type'] as const;

const MIN_ATTR_SAMPLES = 5;

export interface AttributeCorrelation {
	key: string;
	rho: number; // Spearman rank correlation of the ordinal level vs your rating (−1…1)
	n: number;
}

/** For each quality scale, how strongly its level tracks your score (signed
 * Spearman ρ). Answers "does higher animation quality raise my rating more than
 * higher story quality?". Sorted by |ρ|; attributes with <5 rated samples or no
 * variation are dropped (spearman returns ok=false). */
export function attributeCorrelations(items: RatingScoreItem[]): AttributeCorrelation[] {
	const out: AttributeCorrelation[] = [];
	for (const key of QUALITY_SCALE_KEYS) {
		const order = RATING_ATTRIBUTE_OPTIONS[key].options
			.map((o) => o.value)
			.filter((v) => v !== 'not_applicable');
		const rank = new Map(order.map((v, i) => [v, i] as const));
		const pairs: { x: number; y: number }[] = [];
		for (const it of items) {
			const v = getRatingAttr(it, key);
			if (v && isAttrRated(v) && rank.has(v)) pairs.push({ x: rank.get(v)!, y: it.rating });
		}
		const r = spearman(pairs);
		if (r.ok && r.n >= MIN_ATTR_SAMPLES) out.push({ key, rho: r.rho, n: r.n });
	}
	return out.sort((a, b) => Math.abs(b.rho) - Math.abs(a.rho));
}

export interface CategoryEffect {
	value: string;
	mean: number;
	count: number;
	delta: number; // mean − your overall mean for ratings carrying this attribute
}

export interface NominalAttributeEffect {
	key: string;
	overallMean: number;
	eta: number; // correlation ratio (0…1): share of score spread this attribute explains
	n: number;
	categories: CategoryEffect[];
}

/** For each per-choice attribute, the mean score per option vs your overall mean
 * ("when the ending is open, you score ~0.6 higher"). `eta` (correlation ratio)
 * gives a single 0…1 magnitude of how much the attribute explains your score
 * spread, so a near-0 eta says "this doesn't really move your scores". Used for
 * options with no quality direction, where a peaked preference would defeat a ρ. */
export function attributeCategoryEffects(items: RatingScoreItem[]): NominalAttributeEffect[] {
	const out: NominalAttributeEffect[] = [];
	for (const key of PER_CHOICE_KEYS) {
		const rated = items.filter((it) => {
			const v = getRatingAttr(it, key);
			return !!v && isAttrRated(v);
		});
		if (rated.length < MIN_ATTR_SAMPLES) continue;

		const overallMean = mean(rated.map((r) => r.rating));
		const byVal = new Map<string, number[]>();
		for (const it of rated) {
			const v = getRatingAttr(it, key)!;
			const b = byVal.get(v);
			if (b) b.push(it.rating);
			else byVal.set(v, [it.rating]);
		}
		const categories: CategoryEffect[] = [...byVal.entries()]
			.map(([value, rs]) => ({ value, mean: mean(rs), count: rs.length, delta: mean(rs) - overallMean }))
			.sort((a, b) => b.mean - a.mean);

		// eta = sqrt(SS_between / SS_total)
		let ssTotal = 0;
		let ssBetween = 0;
		for (const it of rated) ssTotal += (it.rating - overallMean) ** 2;
		for (const [, rs] of byVal) ssBetween += rs.length * (mean(rs) - overallMean) ** 2;
		const eta = ssTotal > 0 ? Math.sqrt(ssBetween / ssTotal) : 0;

		out.push({ key, overallMean, eta, n: rated.length, categories });
	}
	return out.sort((a, b) => b.eta - a.eta);
}

// ── Rating trend over the sequence of ratings ────────────────────────────────

/** Parse an ISO timestamp to epoch ms; NaN for missing/malformed values so callers
 * can drop them rather than sort/plot a NaN. Comparing on epoch (not the raw string)
 * also normalizes timezone-format differences (Z vs +00:00, precision) between the
 * backend's serialization and the JS cutoff built from `Date`. */
function epochMs(iso: string | null | undefined): number {
	return iso ? Date.parse(iso) : NaN;
}

export interface SequencePoint {
	index: number; // 1-based position in chronological rating order
	score: number;
	mediaUuid: string; // → media detail page on click (mirrors AlignmentPoint)
	title: string;
	nameEng: string | null;
	nameJap: string | null;
	date: string;
}

/** Your scores in the order you rated them (equidistant on the x-axis, not by
 * calendar date) — the substrate for a moving-average trend line. */
export function ratingSequence(items: RatingScoreItem[]): SequencePoint[] {
	// Decorate-sort-undecorate: parse each created_at once (not O(n log n) times in
	// the comparator), dropping unparseable dates in the same pass.
	return items
		.map((it) => ({ it, t: epochMs(it.created_at) }))
		.filter((d) => Number.isFinite(d.t))
		.sort((a, b) => a.t - b.t)
		.map(({ it }, i) => ({
			index: i + 1,
			score: it.rating,
			mediaUuid: it.media_uuid,
			title: it.media_title,
			nameEng: it.media_name_eng,
			nameJap: it.media_name_jap,
			date: it.created_at,
		}));
}

/** Trailing simple moving average. Window is clamped to [1, values.length]; the
 * first window−1 points average over what's available so the line has no gap. */
export function movingAverage(values: number[], window: number): number[] {
	if (!values.length) return [];
	const w = Math.max(1, Math.min(Math.round(window), values.length));
	// Rolling sum: add the entering value, drop the one leaving the trailing window —
	// O(n) with no per-point slice/reduce allocation. The first w−1 points divide by
	// how many are available (i + 1) so the line has no gap.
	const out: number[] = [];
	let sum = 0;
	for (let i = 0; i < values.length; i++) {
		sum += values[i];
		if (i >= w) sum -= values[i - w];
		out.push(sum / Math.min(i + 1, w));
	}
	return out;
}

// ── Cumulative watch time over (rating) time ─────────────────────────────────

export interface CumulativePoint {
	date: string; // the rating's created_at — or `sinceISO` for the carried window-start point
	seconds: number; // cumulative actual watch time up to and including this point
}

/** Cumulative watch time plotted against when you rated each title. The slope is
 * your watch pace — steep early (back-cataloguing), then settling to your ongoing
 * rate. Credits actual watched time (episodes_watched × per-episode runtime) for
 * every status, so on-hold/dropped partials count. `sinceISO` clips the x-axis to
 * a recent window while keeping the y-values absolute, so the recent slope stays
 * truthful.
 *
 * Clipping the x-axis must not clip the RUNNING TOTAL: a clipped window opens with
 * a synthetic point AT `sinceISO` carrying the total as of the last rating *before*
 * it, so the line runs flat from the left edge to the first rating inside the
 * window. This is the mirror of the flat extension to `now` the caller appends, and
 * both exist for the same reason — the plateaus at either end are real. Without the
 * carry the series began at the first in-window rating, so the plot started mid-
 * window with its leading flat stretch missing, and a window containing no ratings
 * at all drew nothing instead of a truthful plateau. */
export function cumulativeWatchTime(items: RatingScoreItem[], sinceISO?: string): CumulativePoint[] {
	// Decorate-sort-undecorate: parse each created_at once instead of in the comparator.
	const sorted = items
		.map((it) => ({ it, t: epochMs(it.created_at) }))
		.filter((d) => Number.isFinite(d.t))
		.sort((a, b) => a.t - b.t);
	let cum = 0;
	// Collapse points that share the exact same created_at — bulk-rating an anime writes
	// them at the same instant — to a single point (the running total at that instant), so
	// they don't stack on one x. Sorted ascending + last-write-wins keeps the highest total.
	const byInstant = new Map<string, CumulativePoint>();
	for (const { it } of sorted) {
		cum += watchedSeconds(it);
		byInstant.set(it.created_at, { date: it.created_at, seconds: cum });
	}
	const pts = [...byInstant.values()];
	// Compare on epoch ms, not the raw string, so the cutoff (built from JS `Date`)
	// clips correctly regardless of timezone-format differences in created_at.
	const since = epochMs(sinceISO);
	if (sinceISO === undefined || !Number.isFinite(since) || !pts.length) return pts;

	// Normalizing findIndex's -1 to `pts.length` ("the whole history precedes the window")
	// collapses the empty-window and first-rating-in-window cases into the same two
	// expressions below, instead of branching on -1 twice.
	const found = pts.findIndex((p) => epochMs(p.date) >= since);
	const start = found === -1 ? pts.length : found;
	const inWindow = pts.slice(start);
	// A rating landing exactly on the cutoff already IS the window-start total, so a
	// baseline there would be a duplicate x — which `step: 'end'` draws as a spurious
	// vertical stub at the left edge.
	if (inWindow.length && epochMs(inWindow[0].date) === since) return inWindow;
	// start === 0 → the window holds the user's first rating, so nothing preceded it.
	return [{ date: sinceISO, seconds: start > 0 ? pts[start - 1].seconds : 0 }, ...inWindow];
}

// ── Watch time ───────────────────────────────────────────────────────────────

/** Estimated seconds the user actually watched of one media: the episodes they
 * watched × the per-episode runtime (`duration_seconds`). Counted for every watch
 * status, so a partly-watched on-hold/dropped series contributes its real time
 * rather than zero. Returns 0 when we can't estimate (no per-episode runtime — e.g.
 * a show with unknown duration), so the result is always finite and non-negative.
 *
 * episodes_watched is clamped to [0, episodes] when the catalog total is known, so a
 * stale over-count can't exceed the full runtime; a completed row with no recorded
 * episodes_watched (legacy, predating per-status counts) falls back to the full run
 * when the catalog total is known, else 0. duration_seconds is used directly (not total_watch_time / episodes)
 * so a currently-airing show with no episode total still credits its watched time. */
export function watchedSeconds(it: RatingScoreItem): number {
	const dur = it.duration_seconds;
	if (!dur || dur <= 0) return 0;
	const eps = it.episodes;
	let watched = episodesWatchedOf(it.episodes_watched, it.watch_status, eps);
	if (eps != null && eps > 0) watched = Math.min(eps, watched); // clamp to known total
	return watched * dur;
}

/** Episodes the user watched of one media, with the completed→full-run fallback for
 * rows that predate per-status episode counts (a completed rating with no recorded
 * count falls back to the full run when the catalog total is known, else 0 —
 * `episodes ?? 0`). Always non-negative. Clamping to the
 * catalog total is left to the caller — `watchedSeconds` clamps it; the anime overview's
 * episode count deliberately shows the raw value and gates the ratio separately. Shared
 * by both so the fallback rule lives in one place. */
export function episodesWatchedOf(
	episodesWatched: number | null,
	watchStatus: WatchStatus,
	episodes: number | null,
): number {
	return Math.max(0, episodesWatched ?? (watchStatus === 'completed' ? (episodes ?? 0) : 0));
}

/** Total actual watch time in seconds across all ratings (every status). The
 * over-time view is the cumulative chart above. */
export function totalWatchTime(items: RatingScoreItem[]): number {
	return items.reduce((a, it) => a + watchedSeconds(it), 0);
}

/** An anime's headline "your score": the plain mean of a rating set, 0 when empty
 * (callers gate on emptiness). Single-sourced so the page and the exported share PNG
 * can't show different numbers. */
export function meanScore(ratings: { rating: number }[]): number {
	return mean(ratings.map((r) => r.rating));
}

