import { api } from '#lib/api.ts';
import { WATCH_STATUS_OPTIONS, type AnimeSearchResult, type FilterOptions, type MediaSearchResult } from '#lib/types/api.ts';
import {
	formatDecimalDigits,
	formatDurationCompact,
	formatNumber,
	formatRelationType,
	formatEndDate,
	formatMonthDay,
	formatPaddedAirDate,
	formatScore,
	formatScoreWithStep,
	formatSeasonFilter,
	watchStatusLabel,
} from '#lib/utils/formatString.ts';

export type ViewType = 'anime' | 'media';
export type SearchType = 'title' | 'description' | 'rating_notes';
export type MatchMode = 'any' | 'all';
/** An Any/All toggle's options: the sheet's Any/All lists and genre groups. */
export const MATCH_MODES = [{ value: 'any' as const, label: 'Any' }, { value: 'all' as const, label: 'All' }];
/** `AiringScope` in media_filter_schema.py. */
export type AiringScope = 'all' | 'main';
export type RatedState = 'none' | 'in_progress' | 'on_hold' | 'dropped' | 'main' | 'all' | 'completed';
export type SortKey =
	| 'relevance' | 'top_rated' | 'score' | 'popularity' | 'added' | 'release' | 'aired' | 'title' | 'random'
	| 'your_rating' | 'announced' | 'for_you';
export type SortDir = 'asc' | 'desc';

/** `GenreGroup` in media_filter_schema.py. */
export interface GenreGroup {
	mode: MatchMode;
	include: string[];
	exclude_mode: MatchMode;
	exclude: string[];
}

/** Genre groups joined by `mode` (`GenreFilter` in media_filter_schema.py, which says why
 * one level of groups is enough). */
export interface GenreFilter {
	mode: MatchMode;
	groups: GenreGroup[];
}

/** The backend's cap on groups. One line, because
 * `test_the_sheet_offers_the_genre_groups_the_search_takes` reads it. */
export const MAX_GENRE_GROUPS = 3;

/** The search's parameters, as the token carries them. A token verifies to every field,
 * unset ones as null or their default, so an optional field may be null as well as absent. */
export interface MediaSearchFilters {
	query: string;
	search_type: SearchType;
	view_type?: ViewType;

	// List filters
	relation_type?: string[] | null;
	media_type?: string[] | null;
	age_rating?: string[] | null;
	airing_status?: string[] | null;
	anime_season?: string[] | null;
	studio_name?: string[] | null;
	original_source?: string[] | null;
	studio_mode?: MatchMode;
	airing_scope?: AiringScope;
	genres?: GenreFilter | null;

	// Range filters
	score_min?: number | null;
	score_max?: number | null;
	scored_by_min?: number | null;
	scored_by_max?: number | null;
	episodes_min?: number | null;
	episodes_max?: number | null;
	duration_per_episode_min?: number | null;
	duration_per_episode_max?: number | null;
	total_watch_time_min?: number | null;
	total_watch_time_max?: number | null;

	top_percent?: number | null;
	/** More than one main-story entry, or at most one. */
	with_sequels?: boolean | null;
	// The caller's own: a union of states, listed or not, and their own score for the row with
	// its rank among theirs — the twins of the score range and `top_percent`.
	rated?: RatedState[] | null;
	watchlisted?: boolean | null;
	recommended?: boolean | null;
	your_score_min?: number | null;
	your_score_max?: number | null;
	your_top_percent?: number | null;

	// Unset = the endpoint's own: relevance, and each key's default direction.
	sort?: SortKey | null;
	sort_dir?: SortDir | null;
}

/** The top-N% steps the filter sheet offers. One line, because
 * `test_the_top_steps_are_the_search_sheets` reads it. */
export const TOP_PRESETS = [5, 10, 20, 50, 75];

/** How many results a search shows. More are requested (`SEARCH_FETCH`), so a full page can
 * say "50+" rather than a count that would be a guess. */
export const SEARCH_LIMIT = 50;

/** The search with nothing typed or applied, which `/search` and its see-all run without a
 * token. Built here alone, so every page running it keys it alike and a see-all finds the
 * search's rows. */
export const defaultSearch = (view: ViewType): MediaSearchFilters => ({ query: '', search_type: 'title', view_type: view });

/** Whether `params` asks for nothing past `defaultSearch(view)`, so it runs as the default
 * search, without a token. Compared by effect: a filter left at its default shows no chip
 * (`filterChips`), and an order the default search takes anyway is its own (`sameOrder`). */
export function isDefaultSearch(params: MediaSearchFilters, view: ViewType): boolean {
	return !params.query?.trim() && (params.search_type ?? 'title') === 'title' && (params.view_type ?? view) === view
		&& sameOrder(params, defaultSearch(view)) && !filterChips(params, view).length;
}

/** A see-all's "Show More" step: a whole number of rows at `SeeAllResults`' 3–6 columns. */
export const SEE_ALL_STEP = 60;

/** What a search asks for: past what it shows, its see-all's first step and one more, so a
 * see-all opened from it paints that step from the rows in hand and knows if more follow. */
export const SEARCH_FETCH = Math.max(SEARCH_LIMIT, SEE_ALL_STEP) + 1;

/** The most a search returns, and so what a search's see-all asks for. One line, because
 * `test_a_search_see_all_asks_for_the_whole_search` reads it against `MAX_SEARCH_LIMIT`. */
export const SEE_ALL_LIMIT = 1000;

/** What each search mode is called, wherever the user sees it. */
export const SEARCH_MODE_LABELS: Record<SearchType, string> = {
	title: 'Title', description: 'Description', rating_notes: 'My notes',
};

/** Which grain a result is: only an anime result carries the aggregate score. */
export function isAnimeResult(row: AnimeSearchResult | MediaSearchResult): row is AnimeSearchResult {
	return 'avg_score' in row;
}

const LIST_FILTER_KEYS = [
	'airing_status', 'anime_season', 'studio_name', 'original_source',
	'media_type', 'relation_type', 'age_rating',
] as const;
export type ListFilterKey = (typeof LIST_FILTER_KEYS)[number];
export type ModeKey = 'studio_mode' | 'airing_scope';

/** A toggle a list carries beside its name, over a param of its own. */
export interface ListMode {
	key: ModeKey;
	/** What the toggle is, after the list's label, to a screen reader. */
	name: string;
	options: { value: string; label: string }[];
	/** What the backend reads while the param is unset. */
	fallback: string;
	/** Read at the anime grain only, so the media view neither offers nor reads it. */
	animeOnly?: boolean;
	/** The list's values as its chip reads them under the mode's `value`. */
	terms: (names: readonly string[], value: string) => Term[];
	/** What the list reads under the mode, as an `InfoTip` beside its name wherever the toggle shows. */
	hint?: { text?: string; terms?: { label: string; title: string }[] };
}

/** The With sequels filter's words and its tip, which the sheet's toggle and the chip share. */
export const WITH_SEQUELS: { label: string; yes: string; no: string; hint: NonNullable<ListMode['hint']> } = {
	label: 'With sequels', yes: 'Only', no: 'None',
	hint: {
		text: "Counts an anime's main-story entries: its seasons, movies and remakes.",
		terms: [
			{ label: 'Only', title: 'two or more entries' },
			{ label: 'None', title: 'a single entry' },
		],
	},
};

export interface ListFilter {
	label: string;
	/** A list without one matches any of its values. */
	mode?: ListMode;
	mediaOnly?: boolean;
	/** Every media carries one of its values. Unset, a list can be blank, which no option
	 * offers, so every option chosen still drops the media with none: the safe side for a new list. */
	alwaysSet?: boolean;
	/** Display label for a raw value, which stays what the backend receives. */
	format?: (value: string) => string;
}

/** Every list filter, once: the sheet and the chips both read it, so a list's name, its
 * mode and how its values display can't differ between them. */
export const LIST_FILTERS: Record<ListFilterKey, ListFilter> = {
	airing_status: {
		label: 'Airing status', alwaysSet: true,
		mode: {
			key: 'airing_scope', name: 'scope', options: [{ value: 'main', label: 'Main' }, { value: 'all', label: 'All' }],
			fallback: 'all', animeOnly: true,
			terms: (names, scope) => scope === 'main'
				? [...nameTerms(names, 'any'), { text: ', ' }, { text: 'main story', whole: true }]
				: nameTerms(names, 'any'),
			// Each status on its own line, since an anime can match several: one airing with a
			// sequel announced is Currently Airing and Not yet aired both.
			hint: {
				terms: [
					{ label: 'Currently Airing', title: 'an entry airing now' },
					{ label: 'Finished Airing', title: 'nothing airing, something finished' },
					{ label: 'Not yet aired', title: 'an entry still to air' },
					{ label: 'Main', title: 'reads only the main story' },
				],
			},
		},
	},
	anime_season: { label: 'Season', format: formatSeasonFilter },
	studio_name: {
		label: 'Studios',
		mode: {
			key: 'studio_mode', name: 'match mode', options: MATCH_MODES, fallback: 'any',
			terms: (names, mode) => nameTerms(names, mode as MatchMode),
		},
	},
	original_source: { label: 'Source' },
	media_type: { label: 'Media type', alwaysSet: true },
	relation_type: { label: 'Relation type', mediaOnly: true, alwaysSet: true, format: formatRelationType },
	age_rating: { label: 'Age rating' },
};

// Every non-empty value goes out as a query param, a list as repeated keys and an object
// (the genre groups) as JSON. Null and absent stay out, so a verified token's unset fields
// fall back to the endpoint's defaults; `watchlisted=false` is a value and goes.
function buildSearchParams(params: MediaSearchFilters, limit?: number): URLSearchParams {
	const searchParams = new URLSearchParams();
	for (const [key, value] of Object.entries(params)) {
		if (value === null || value === undefined || value === '') continue;
		for (const v of Array.isArray(value) ? value : [value]) {
			searchParams.append(key, typeof v === 'object' ? JSON.stringify(v) : String(v));
		}
	}
	if (limit !== undefined) searchParams.set('limit', String(limit));
	return searchParams;
}

export async function fetchSearchResults(params: MediaSearchFilters, limit?: number): Promise<MediaSearchResult[]> {
	return api.get<MediaSearchResult[]>('/search/media', { params: buildSearchParams(params, limit) });
}

export async function fetchAnimeSearchResults(params: MediaSearchFilters, limit?: number): Promise<AnimeSearchResult[]> {
	return api.get<AnimeSearchResult[]>('/search/anime', { params: buildSearchParams(params, limit) });
}

export async function fetchMatchingAnimeUuids(filters: MediaSearchFilters): Promise<string[]> {
	return api.get<string[]>('/search/anime/uuids', { params: buildSearchParams(filters) });
}

export async function fetchAnimeRanks(params: MediaSearchFilters): Promise<Record<string, number>> {
	return api.get<Record<string, number>>('/search/anime/ranks', { params: buildSearchParams(params) });
}

// ---------------------------------------------------------------------------
// Sort
// ---------------------------------------------------------------------------

export interface SortOption {
	value: SortKey;
	label: string;
	/** What the key orders by, shown under it in the menu. */
	hint: string;
	/** What each direction reads as. A key whose reverse means nothing has none: the
	 * query's own order, or a shuffle, which reversed is just another shuffle. */
	dir?: Record<SortDir, string>;
	/** Set on a key over the caller's own data, which a guest can't sort by: why, in the menu. */
	guest?: string;
}

/** Every sort the search knows, in menu order. */
export const SORT_OPTIONS: SortOption[] = [
	{ value: 'relevance', label: 'Best match', hint: 'How closely it matches your query' },
	{
		value: 'top_rated', label: 'Top rated', hint: 'MAL score weighted by how many voted',
		dir: { desc: 'Highest first', asc: 'Lowest first' },
	},
	{ value: 'score', label: 'Score', hint: 'The MAL score alone', dir: { desc: 'Highest first', asc: 'Lowest first' } },
	{
		value: 'popularity', label: 'Popularity', hint: 'How many people voted on MAL',
		dir: { desc: 'Most votes first', asc: 'Fewest votes first' },
	},
	{
		value: 'added', label: 'Newest added', hint: 'When it joined the library',
		dir: { desc: 'Newest first', asc: 'Oldest first' },
	},
	{
		value: 'announced', label: 'Newest announcement', hint: 'When its latest announcement was added',
		dir: { desc: 'Newest first', asc: 'Oldest first' },
	},
	{
		value: 'release', label: 'Release date', hint: 'Next announced, else last aired season',
		dir: { asc: 'Oldest first', desc: 'Newest first' },
	},
	{
		value: 'aired', label: 'Latest aired', hint: 'Last or coming finale, else airing or next season',
		dir: { desc: 'Newest first', asc: 'Oldest first' },
	},
	{ value: 'title', label: 'Title A–Z', hint: 'In your name language', dir: { asc: 'A to Z', desc: 'Z to A' } },
	{ value: 'random', label: 'Random (daily)', hint: 'Same shuffle for everyone today' },
	{
		value: 'your_rating', label: 'Your rating', hint: 'Your mean rating, unrated last',
		dir: { desc: 'Highest first', asc: 'Lowest first' }, guest: 'Guest accounts have no ratings to sort by',
	},
	// No direction: the ranking reversed is no order anyone wants.
	{
		value: 'for_you', label: 'For you', hint: 'Recommendation of what to start next',
		guest: 'Guest accounts get no recommendations',
	},
];

/** The sorts over the caller's own data. */
export const PERSONAL_SORTS = SORT_OPTIONS.filter((o) => o.guest).map((o) => o.value);

// The keys the backend ascends unless told otherwise; the rest descend. One line, because
// a backend test reads it against `media_filter_schema.ASCENDING_SORTS`.
export const ASCENDING_SORTS: SortKey[] = ['title', 'release', 'for_you'];

// The keys offered without a `dir`, which the backend orders its one way whatever `sort_dir`
// says. One line, because a backend test reads it against `media_filter_schema.UNDIRECTED_SORTS`.
export const UNDIRECTED_SORTS: SortKey[] = ['relevance', 'random', 'for_you'];

/** The sorts the menu offers: Best match only with a query to match. */
export function offeredSorts(params: MediaSearchFilters): SortOption[] {
	return SORT_OPTIONS.filter((o) => o.value !== 'relevance' || params.query?.trim());
}

/** The order the results are actually in: relevance read as the backend reads it
 * (docs/features/search.md, Sorting), shown rather than hidden. */
export function effectiveSort(params: MediaSearchFilters): { sort: SortKey; option: SortOption; dir: SortDir | null } {
	const requested = params.sort ?? 'relevance';
	const sort = requested === 'relevance' && !params.query?.trim() ? 'top_rated' : requested;
	const option = SORT_OPTIONS.find((o) => o.value === sort)!;
	if (!option.dir) return { sort, option, dir: null };
	// The requested key, as the backend checks it: relevance read as top rated takes no direction.
	const dir = UNDIRECTED_SORTS.includes(requested) ? undefined : params.sort_dir;
	return { sort, option, dir: dir ?? (ASCENDING_SORTS.includes(sort) ? 'asc' : 'desc') };
}

/** Whether two searches list in the same order, compared by effect: a sort chosen by hand
 * that a search takes anyway is no other order. */
export function sameOrder(a: MediaSearchFilters, b: MediaSearchFilters): boolean {
	const first = effectiveSort(a);
	const second = effectiveSort(b);
	return first.sort === second.sort && first.dir === second.dir;
}

/** The one season a search is pinned to, which a browse row names in a pill. */
export function pinnedSeason(params: MediaSearchFilters): string | null {
	return params.anime_season?.length === 1 ? formatSeasonFilter(params.anime_season[0]) : null;
}

/** A poster tile's one line: what its list is ordered by, where the tile has no other
 * place for it. `sort` is the order the results are actually in (`effectiveSort`).
 * `airing` marks a line about a season airing now. */
export function sortLine(
	sort: SortKey, row: AnimeSearchResult | MediaSearchResult, ratingStep: number, now: Date = new Date(),
): { text: string; airing: boolean } | null {
	const text = lineText(sort, row, ratingStep, now);
	return text == null ? null : { text, airing: sort === 'aired' && !!row.airing_now };
}

function lineText(
	sort: SortKey, row: AnimeSearchResult | MediaSearchResult, ratingStep: number, now: Date,
): string | null {
	const [score, votes] = isAnimeResult(row) ? [row.avg_score, row.avg_scored_by] : [row.score, row.scored_by];
	switch (sort) {
		case 'top_rated':
			return row.score_top_percent != null ? `Top ${row.score_top_percent}%` : null;
		case 'score':
			// The number only: the tile draws its own star in front.
			return score != null ? `${score}` : null;
		case 'popularity':
			return `${formatNumber(votes)} votes`;
		case 'added':
			return `Added ${formatMonthDay(row.added_at)}`;
		case 'announced':
			return row.announced_at ? `Announced ${formatMonthDay(row.announced_at)}` : null;
		case 'release':
			return row.sort_season ?? null;
		case 'aired':
			if (row.airing_now) return row.finale_on ? `Finale ${formatEndDate(row.finale_on, now)}` : 'Airing';
			if (row.finale_year) return `Finished ${row.finale_year}`;
			return row.finale_on ? `Finished ${formatPaddedAirDate(row.finale_on, now)}` : (row.sort_season ?? null);
		case 'your_rating':
			return row.your_rating != null ? `You: ${formatScoreWithStep(row.your_rating, ratingStep)}` : null;
		default:
			return null;
	}
}

/** The announced entry's type, when another type outnumbers it in the rest of the main story —
 * a movie for a TV show — and so is worth naming on the tile; a tie names nothing. The
 * announcement is in `main_story_types` itself, so it is left out, or it would tie a
 * one-season TV. */
export function unusualAnnouncedType(row: AnimeSearchResult): string | null {
	const announced = row.announced_type;
	if (!announced) return null;
	const types = row.main_story_types;
	const rest = (types.find((t) => t.media_type === announced)?.count ?? 1) - 1;
	return types.some((t) => t.media_type !== announced && t.count > rest) ? announced : null;
}

/** The applied search with a new query and mode. A different query starts from Best match:
 * a sort chosen for the last query would bury the new one's intended hit. A mode switch
 * keeps the sort. */
export function withQuery(params: MediaSearchFilters, query: string, mode: SearchType): MediaSearchFilters {
	const next = { ...params, query, search_type: mode };
	return query.trim() === (params.query ?? '').trim() ? next : omitKeys(next, ['sort', 'sort_dir']);
}

// ---------------------------------------------------------------------------
// Rated states, per grain — a state of the other grain is refused (docs/features/search.md).
// ---------------------------------------------------------------------------

// The states a watch status names take its label, so a chip reads like the rating's badge.
export const RATED_STATES: Record<ViewType, { value: RatedState; label: string }[]> = {
	anime: [
		{ value: 'none', label: 'Unrated' },
		{ value: 'in_progress', label: 'In Progress' },
		{ value: 'on_hold', label: watchStatusLabel('on_hold') },
		{ value: 'dropped', label: watchStatusLabel('dropped') },
		{ value: 'main', label: 'Main Done' },
		{ value: 'all', label: 'All Done' },
	],
	media: [{ value: 'none', label: 'Unrated' }, ...WATCH_STATUS_OPTIONS],
};

/** The toggle a list offers in `view`, if any, with the value it reads: its param, else the
 * backend's default. The sheet draws it and the chip words it, so the two can't disagree. */
export function offeredMode(
	params: MediaSearchFilters, key: ListFilterKey, view: ViewType,
): { mode: ListMode; value: string } | null {
	const mode = LIST_FILTERS[key].mode;
	if (!mode || (mode.animeOnly && view === 'media')) return null;
	return { mode, value: params[mode.key] ?? mode.fallback };
}

/** Names as a chip reads them, each `whole` with the "or" or "&" before it, so a line
 * starts on that joiner as it does on a group's AND / OR. */
const nameTerms = (names: readonly string[], mode: MatchMode): Term[] => names.flatMap((name, at) =>
	at ? [{ text: ' ' }, { text: `${mode === 'all' ? '&' : 'or'} ${name}`, whole: true }] : [{ text: name, whole: true }]);

const coversAll = (chosen: readonly string[] | null | undefined, all: readonly string[] = []) =>
	all.length > 0 && all.every((option) => chosen?.includes(option));

/** A selection of everything filters nothing, so it goes out as no filter: every rated
 * state — which also keeps the anime grain's list under the token's list cap
 * (`MAX_ITEMS`) — or every option of a list every media has a value in, airing status's main
 * scope included, since every anime is anchored on a main-story media. A list matched any or
 * all (`MATCH_MODES`) is never that, since a media carries several of its values or none. A
 * genre group with nothing picked goes, and nothing else of the genres (why:
 * `GenreFilterField`). */
export function normalizeFilters(
	params: MediaSearchFilters, view: ViewType, offered: Partial<Pick<FilterOptions, ListFilterKey>>,
): MediaSearchFilters {
	const out = { ...params };
	if (coversAll(out.rated, RATED_STATES[view].map((s) => s.value))) out.rated = undefined;
	for (const key of LIST_FILTER_KEYS) {
		if (LIST_FILTERS[key].alwaysSet && coversAll(out[key], offered[key])) out[key] = undefined;
	}
	const groups = out.genres ? filledGroups(out.genres) : [];
	out.genres = groups.length ? { ...out.genres!, groups } : undefined;
	return out;
}

// ---------------------------------------------------------------------------
// Genre groups
// ---------------------------------------------------------------------------

export const isEmptyGroup = (group: GenreGroup) => !group.include.length && !group.exclude.length;
const filledGroups = (genres: GenreFilter) => genres.groups.filter((g) => !isEmptyGroup(g));

type Has = (genre: string) => boolean;

/** Whether a row carries any or all of `names` — none carries any of an empty list. */
const carries = (names: string[], mode: MatchMode, has: Has) =>
	names.length > 0 && (mode === 'all' ? names.every(has) : names.some(has));

const groupPasses = (g: GenreGroup, has: Has) =>
	(!g.include.length || carries(g.include, g.mode, has)) && !carries(g.exclude, g.exclude_mode, has);

const joined = (mode: MatchMode, groups: GenreGroup[], has: Has) =>
	mode === 'all' ? groups.every((g) => groupPasses(g, has)) : groups.some((g) => groupPasses(g, has));

/** Whether a row carrying the genres `has` passes — the backend's `_genre_match`, row by row. */
export const matchesGenres = (genres: GenreFilter, has: Has) => joined(genres.mode, genres.groups, has);

// Past this many genres named both ways a check would try over 65k settings, so it is
// skipped. No check reaches it at the group and list caps; it guards a raised cap, where
// a warning would then be missing but never wrong.
const MAX_TRIED = 16;

/** Whether some set of genres makes `holds` true. It is exact because `holds` is built
 * from groups, which only ever gain from a genre they include and lose from one they
 * exclude: the genres in `rising` alone are best carried, those in `falling` alone best
 * not, and only the genres in both need each setting tried. */
function satisfiable(holds: (has: Has) => boolean, rising: Set<string>, falling: Set<string>): boolean {
	const mixed = [...rising].filter((genre) => falling.has(genre));
	if (mixed.length > MAX_TRIED) return true;
	const bit = new Map(mixed.map((genre, at) => [genre, 1 << at]));
	for (let bits = 0; bits < 2 ** mixed.length; bits++) {
		const has = (genre: string) => {
			const flag = bit.get(genre);
			return flag === undefined ? rising.has(genre) : (bits & flag) !== 0;
		};
		if (holds(has)) return true;
	}
	return false;
}

const included = (groups: GenreGroup[]) => new Set(groups.flatMap((g) => g.include));
const excluded = (groups: GenreGroup[]) => new Set(groups.flatMap((g) => g.exclude));
const union = (a: Set<string>, b: Set<string>) => new Set([...a, ...b]);

/** What the user built but may not mean, as opposed to a combination no anime happens to
 * carry yet, which may come:
 * - the whole can never match (a contradiction: "Drama" and "without Drama"), or always
 *   does (a tautology: "Drama" or "without Drama");
 * - else the groups that change nothing (`idle`, indexes into `genres.groups`): the search
 *   matches the same anime without them. Taken in order, each against the groups not
 *   already idle, so of two identical groups only the first is, and all of them can go
 *   together. */
export function checkGenres(genres: GenreFilter): { warning: string | null; idle: number[] } {
	const groups = filledGroups(genres);
	if (!groups.length) return { warning: null, idle: [] };
	const up = included(groups);
	const down = excluded(groups);
	if (!satisfiable((has) => joined(genres.mode, groups, has), up, down)) {
		return { warning: 'No anime can match this: a genre is both required and excluded.', idle: [] };
	}
	if (!satisfiable((has) => !joined(genres.mode, groups, has), down, up)) {
		return { warning: 'Every anime matches this, so it filters nothing.', idle: [] };
	}

	let kept = groups;
	const idle: number[] = [];
	for (const group of groups) {
		const others = kept.filter((g) => g !== group);
		if (!others.length) continue;
		// Under all, a group changes nothing when it matches all the others do; under any,
		// when the others match all it does.
		const [narrow, wide] = genres.mode === 'all' ? [others, [group]] : [[group], others];
		const escapes = satisfiable(
			(has) => joined('all', narrow, has) && !joined(genres.mode, wide, has),
			union(included(narrow), excluded(wide)),
			union(excluded(narrow), included(wide)),
		);
		if (!escapes) {
			kept = others;
			idle.push(genres.groups.indexOf(group));
		}
	}
	if (!idle.length) return { warning: null, idle };
	const names = idle.map((at) => at + 1).join(' and ');
	const warning = idle.length === 1
		? `Group ${names} changes nothing: the search matches the same anime without it.`
		: `Groups ${names} change nothing: the search matches the same anime without them.`;
	return { warning, idle };
}

/** A piece of a chip's text (`ExpressionText`); `keyword` marks the words a genre
 * expression is built from, and `whole` one value. */
export interface Term {
	text: string;
	keyword?: boolean;
	whole?: boolean;
}

/** The groups in words, in the shape of the sheet's cards: "Fantasy or Isekai, without
 * Drama"; several groups each in parentheses, joined by "AND" or "OR" in capitals as the
 * divider between the cards is, so the join between groups stands apart from the "or" and
 * "&" inside one. Never rewritten into alternatives: that would no longer match the cards,
 * and it multiplies — three groups of five, joined by AND, are 125 alternatives. Empty
 * groups say nothing. One part per group, every one after the first led by its joiner, for
 * `ExpressionText`, which the chips and the Reads line render through. */
export function describeGenreTerms(genres: GenreFilter): Term[][] {
	const groups = filledGroups(genres);
	return groups.map((g, at) => {
		const terms: Term[] = [];
		if (at) terms.push({ text: genres.mode === 'all' ? 'AND' : 'OR', keyword: true }, { text: ' ' });
		const parenthesised = groups.length > 1 && g.include.length + g.exclude.length > 1;
		if (parenthesised) terms.push({ text: '(' });
		terms.push(...nameTerms(g.include, g.mode));
		if (g.exclude.length) {
			const together = g.exclude_mode === 'all' && g.exclude.length > 1;
			if (g.include.length) terms.push({ text: ', ' });
			terms.push({ text: 'without', keyword: true }, { text: ' ' }, ...nameTerms(g.exclude, g.exclude_mode));
			if (together) terms.push({ text: ' ' }, { text: 'together', keyword: true });
		}
		if (parenthesised) terms.push({ text: ')' });
		return terms;
	});
}

const textOf = (parts: Term[][]) => parts.map((part) => part.map((term) => term.text).join('')).join(' ');

export const describeGenres = (genres: GenreFilter) => textOf(describeGenreTerms(genres));

// ---------------------------------------------------------------------------
// Range filters
// ---------------------------------------------------------------------------

export type RangeKey = 'score' | 'scored_by' | 'episodes' | 'duration_per_episode' | 'total_watch_time';
export type RangeParam = `${RangeKey}_${'min' | 'max'}`;

export interface RangeFilter {
	label: string;
	step: number;
	/** Log scale, for the ranges whose values span orders of magnitude. */
	log?: boolean;
	mediaOnly?: boolean;
	format: (value: number) => string;
}

export const RANGE_FILTERS: Record<RangeKey, RangeFilter> = {
	score: { label: 'Score', step: 0.01, format: (v) => formatDecimalDigits(v, 2) },
	scored_by: { label: 'Scored by', step: 0.1, log: true, format: formatNumber },
	episodes: { label: 'Episodes', step: 0.1, log: true, format: formatNumber },
	duration_per_episode: { label: 'Duration per episode', step: 60, mediaOnly: true, format: formatDurationCompact },
	total_watch_time: { label: 'Total watch time', step: 0.1, log: true, format: formatDurationCompact },
};

export const rangeParams = (key: RangeKey): [RangeParam, RangeParam] => [`${key}_min`, `${key}_max`];

// ---------------------------------------------------------------------------
// Applied-filter chips
// ---------------------------------------------------------------------------

export interface FilterChip {
	id: string;
	/** The group, shown bold; absent where the value names itself ("Top 20%"). */
	name?: string;
	/** The value in groups and terms, as `ExpressionText` renders it — one run but for genres. */
	parts: Term[][];
	/** Both as one line: the remove button's accessible name, and what tests compare. */
	label: string;
	/** What removing the chip clears. */
	keys: (keyof MediaSearchFilters)[];
	/** Why the filter may not do what it reads as (`checkGenres`). */
	warning?: string;
}

/** A range as a chip reads it. */
const rangeText = (min: number | null | undefined, max: number | null | undefined, format: (v: number) => string) =>
	min != null && max != null ? `${format(min)}–${format(max)}` : min != null ? `≥ ${format(min)}` : `≤ ${format(max!)}`;

const chip = (
	id: string, name: string | undefined, value: string | Term[][], keys: FilterChip['keys'],
): FilterChip => {
	const parts = typeof value === 'string' ? [[{ text: value }]] : value;
	const text = textOf(parts);
	return { id, name, parts, label: name ? `${name} ${text}` : text, keys };
};

/** One chip per applied filter group. A group set to its default (a mode alone) is no chip. */
export function filterChips(params: MediaSearchFilters, view: ViewType): FilterChip[] {
	const chips: FilterChip[] = [];

	if (params.rated?.length) {
		const labels = RATED_STATES[view].filter((s) => params.rated!.includes(s.value)).map((s) => s.label);
		chips.push(chip('rated', 'Rated:', [nameTerms(labels, 'any')], ['rated']));
	}
	if (params.your_score_min != null || params.your_score_max != null) {
		const text = rangeText(params.your_score_min, params.your_score_max, formatScore);
		chips.push(chip('your_score', 'Your score', text, ['your_score_min', 'your_score_max']));
	}
	if (params.your_top_percent != null) {
		chips.push(chip('your_top_percent', undefined, `Your top ${params.your_top_percent}%`, ['your_top_percent']));
	}
	if (params.watchlisted != null) {
		chips.push(chip('watchlisted', undefined, params.watchlisted ? 'In watchlist' : 'Not in watchlist', ['watchlisted']));
	}
	// The sheet only sets true; a link carrying false still shows, so it never filters unseen.
	if (params.recommended != null) {
		chips.push(chip('recommended', undefined, params.recommended ? 'Recommended' : 'Not recommended', ['recommended']));
	}
	if (params.with_sequels != null) {
		const { label, yes, no } = WITH_SEQUELS;
		chips.push(chip('with_sequels', `${label}:`, params.with_sequels ? yes : no, ['with_sequels']));
	}
	if (params.top_percent != null) {
		chips.push(chip('top_percent', undefined, `Top ${params.top_percent}%`, ['top_percent']));
	}

	const genreParts = params.genres ? describeGenreTerms(params.genres) : [];
	if (genreParts.length) {
		const { warning } = checkGenres(params.genres!);
		chips.push({ ...chip('genres', 'Genres:', genreParts, ['genres']), ...(warning && { warning }) });
	}

	for (const key of LIST_FILTER_KEYS) {
		const values = params[key];
		if (!values?.length) continue;
		const { label, mode, format } = LIST_FILTERS[key];
		const shown = format ? values.map(format) : values;
		const offered = offeredMode(params, key, view);
		const terms = offered ? offered.mode.terms(shown, offered.value) : nameTerms(shown, 'any');
		chips.push(chip(key, `${label}:`, [terms], mode ? [key, mode.key] : [key]));
	}

	for (const [key, range] of Object.entries(RANGE_FILTERS) as [RangeKey, RangeFilter][]) {
		const [minKey, maxKey] = rangeParams(key);
		const min = params[minKey];
		const max = params[maxKey];
		if (min == null && max == null) continue;
		chips.push(chip(key, range.label, rangeText(min, max, range.format), [minKey, maxKey]));
	}

	return chips;
}

export function omitKeys(params: MediaSearchFilters, keys: (keyof MediaSearchFilters)[]): MediaSearchFilters {
	const rest = { ...params };
	for (const key of keys) delete rest[key];
	return rest;
}

// ---------------------------------------------------------------------------
// The anime <-> media toggle
// ---------------------------------------------------------------------------

/** What survives a switch between the grains. `carry` means the same thing at both;
 * `drop` doesn't translate — relation type exists only per media, the airing scope only per
 * anime (a media has one status), and the ranges other
 * than the 0–10 scores sit on scales that differ between one media and an aggregate;
 * `common` keeps the rated states both grains have. Every field is classified, so a new
 * one fails to compile until someone decides. */
const ACROSS_VIEWS = {
	query: 'carry', search_type: 'carry', view_type: 'drop',
	relation_type: 'drop', media_type: 'carry', age_rating: 'carry', airing_status: 'carry',
	anime_season: 'carry', studio_name: 'carry', original_source: 'carry',
	studio_mode: 'carry', airing_scope: 'drop', genres: 'carry',
	score_min: 'carry', score_max: 'carry',
	scored_by_min: 'drop', scored_by_max: 'drop', episodes_min: 'drop', episodes_max: 'drop',
	duration_per_episode_min: 'drop', duration_per_episode_max: 'drop',
	total_watch_time_min: 'drop', total_watch_time_max: 'drop',
	top_percent: 'carry', with_sequels: 'carry', rated: 'common', watchlisted: 'carry', recommended: 'carry',
	your_score_min: 'carry', your_score_max: 'carry', your_top_percent: 'carry',
	sort: 'carry', sort_dir: 'carry',
} as const satisfies Record<keyof Required<MediaSearchFilters>, 'carry' | 'drop' | 'common'>;

const COMMON_RATED = RATED_STATES.anime
	.map((s) => s.value)
	.filter((state) => RATED_STATES.media.some((s) => s.value === state));

export function carryAcrossView(params: MediaSearchFilters, view: ViewType): MediaSearchFilters {
	const carried: Record<string, unknown> = { view_type: view };
	for (const [key, rule] of Object.entries(ACROSS_VIEWS)) {
		const value = params[key as keyof MediaSearchFilters];
		if (value == null || rule === 'drop') continue;
		if (rule === 'carry') carried[key] = value;
		else {
			const kept = (value as RatedState[]).filter((s) => COMMON_RATED.includes(s));
			if (kept.length) carried[key] = kept;
		}
	}
	return carried as unknown as MediaSearchFilters;
}

// ---------------------------------------------------------------------------
// Guests
// ---------------------------------------------------------------------------

/** What a guest is told when `stripForGuest` dropped something from their link. */
export const GUEST_STRIPPED_NOTICE =
	"This link used ratings, notes, the watchlist or recommendations, which guest accounts don't have, so it opened without them — a notes search runs on titles instead.";

/** The filters over the caller's own ratings, watchlist and recommendations. */
const OWN_FILTERS = ['rated', 'watchlisted', 'recommended', 'your_score_min', 'your_score_max', 'your_top_percent'] as const;

/** Whether a search, or a filter set's part of one, reads the caller's own data — what a
 * guest is refused (docs/features/search.md, Personal filters and sort). */
export function readsOwnData(params: Partial<MediaSearchFilters>): boolean {
	const set = (value: unknown) => (Array.isArray(value) ? value.length > 0 : value != null);
	return OWN_FILTERS.some((key) => set(params[key])) || PERSONAL_SORTS.includes(params.sort ?? 'relevance')
		|| params.search_type === 'rating_notes';
}

/** The search as a guest would get it: with no ratings or watchlist, a guest passes a filter
 * on that empty side for every anime, so it goes. Anything over their data that is left
 * still `readsOwnData`. */
export function forGuest(params: MediaSearchFilters): MediaSearchFilters {
	const passesAll: (keyof MediaSearchFilters)[] = [];
	if (params.rated?.includes('none')) passesAll.push('rated');
	if (params.watchlisted === false) passesAll.push('watchlisted');
	return omitKeys(params, passesAll);
}

/** A shared link opened by a guest: drop what `readsOwnData` names, and say whether anything
 * went, so the page can tell them. Notes fall back to a title search. */
export function stripForGuest(params: MediaSearchFilters): { params: MediaSearchFilters; stripped: boolean } {
	const byOwn = PERSONAL_SORTS.includes(params.sort ?? 'relevance');
	const notes = params.search_type === 'rating_notes';
	const stripped = readsOwnData(params);
	if (!stripped) return { params, stripped };
	const kept = omitKeys(params, byOwn ? [...OWN_FILTERS, 'sort', 'sort_dir'] : [...OWN_FILTERS]);
	return { params: notes ? { ...kept, search_type: 'title' } : kept, stripped };
}
