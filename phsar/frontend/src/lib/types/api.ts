/** TypeScript types mirroring backend Pydantic schemas */
import type { ThemeKey } from '#lib/themes.ts';
import type { MediaSearchFilters, RatedState } from '#lib/utils/search.ts';

// Auth
export interface TokenResponse {
	access_token: string;
	token_type: string;
}

// Maintenance window status (GET /maintenance/status, public)
export interface MaintenanceStatus {
	active: boolean;
	scheduled_at: string | null; // ISO 8601
}

// Media
export interface MediaConnected {
	mal_id: number;
	mal_url: string;
	title: string;
	name_eng: string | null;
	name_jap: string | null;
	other_names: string[];
	media_type: string;
	relation_type: string;
	age_rating: string | null;
	description: string | null;
	original_source: string | null;
	cover_image: string | null;
	score: number | null;
	scored_by: number;
	episodes: number | null;
	anime_season_name: string | null;
	anime_season_year: number | null;
	airing_status: string;
	aired_from: string | null;
	aired_to: string | null;
	aired_to_year: number | null;
	duration: string | null;
	duration_seconds: number | null;
	genres: string[];
	studio: string[];
	anime_uuid: string;
	anime_title: string;
	anime_name_eng: string | null;
	anime_name_jap: string | null;
	anime_other_names: string[];
	uuid: string;
	total_watch_time: number | null;
	age_rating_numeric: number | null;
}

// A media-view search hit: MediaConnected plus whether the caller has rated it.
export interface MediaSearchResult extends MediaConnected, SortValues {
	is_rated: boolean;
	/** Notes search only: the caller's note on this media. */
	matched_note?: string | null;
}

/** What a search hit is ordered by: docs/features/search.md#sorting. */
export interface SortValues {
	added_at: string;
	score_top_percent?: number | null;
	sort_season?: string | null;
	/** A calendar date, as `"2026-09-21"`; a passed one MAL may have padded. What it holds:
	 * `SortValueFields.finale_on` in media_filter_schema.py. */
	finale_on?: string | null;
	/** `SortValueFields.finale_year` in media_filter_schema.py. */
	finale_year?: number | null;
	airing_now?: boolean | null;
	announced_at?: string | null;
	announced_type?: string | null;
	your_rating?: number | null;
	/** Under the `for_you` sort, a ranked row's verdict and reasons; null for an anime the
	 *  ranking doesn't hold. */
	recommendation?: Recommendation | null;
}

/** An anime's place in the caller's ranking (`recommendation_schema.RecommendationOut`):
 *  docs/features/recommender.md, "Verdicts, the hot tier and reasons". */
export interface Recommendation {
	verdict: 'recommended' | 'ranked' | 'not_recommended';
	/** In the hot tier: ranked after the rest, the user's hot level holding it back. */
	held: boolean;
	/** Why it reads hot, whatever the level, in the backend's `HOT_REASONS` order; empty when it doesn't. */
	hot: HotReason[];
	lines: RecommendationLine[];
}

/** Why an anime reads hot (`recommendation.HotReason`): a season airing, or one due next season. */
export type HotReason = 'airing' | 'soon';

/** Why an anime is not in the caller's ranking (`recommendation_schema.NotRanked`). */
export type NotRanked = 'off_map' | 'unaired' | 'waiting' | 'finished' | 'dropped';

/** The anime page's dot (`recommendation_schema.AnimeRecommendation`): exactly one is set. */
export interface AnimeRecommendation {
	recommendation: Recommendation | null;
	not_ranked: NotRanked | null;
}

export type RecommendationFamily = 'list' | 'timing' | 'taste' | 'quality' | 'length';

/** A line's timing, as `recommendation_schema.Timing` carries it. */
export interface RecommendationTiming {
	facet: 'genre' | 'sector' | 'region' | 'length' | 'list' | 'mal' | 'release' | 'finale_fresh' | 'finale_sequel' | 'continuation';
	multiplier: number;
	ago: number | null;
	in_import: boolean;
	band?: [number, number] | null;
	genre?: string | null;
	continuation?: boolean | null;
	first_year?: number | null;
	last_year?: number | null;
}

/** One concept's reason, as `recommendation_schema.ReasonLine` carries it. */
export type RecommendationLine = { family: RecommendationFamily; multiplier: number; timing: RecommendationTiming | null } & (
	| { concept: 'watchlist'; priority: number; list_name?: string | null; listed_ago?: number | null }
	| { concept: 'continuation'; continues: boolean; last_watched_ago?: number | null; in_import?: boolean }
	| { concept: 'finale'; days: number }
	| { concept: 'release'; year: number }
	| { concept: 'genre'; genres: string[] }
	| { concept: 'galaxy'; sector: string | null; region: string | null }
	| { concept: 'length'; hours: number }
	| { concept: 'mal'; top_percent: number | null }
	| { concept: 'predicted_score'; percentile: number; own: boolean }
	| { concept: 'favourite'; anime: string | null; title: string | null }
	| { concept: 'hidden_gem'; score: number; votes: number }
	| { concept: 'next_part'; rate: number }
);

// How far the caller has got with one anime (GET /ratings/coverage); the states are in
// docs/features/ratings.md. An anime the caller has not rated is absent.
export interface AnimeRatingCoverage {
	anime_uuid: string;
	state: Exclude<RatedState, 'none' | 'completed'>;
	score: number;
	/** That score's "Top N%" among the caller's rated anime, by the search badge's rule. */
	top_percent: number;
}

// Genre name + description (GET /filters/genres) — powers genre-badge tooltips
export interface GenreOut {
	name: string;
	description: string | null;
}

// Filter options (GET /filters/options)
export interface FilterOptions {
	relation_type: string[];
	media_type: string[];
	age_rating: string[];
	airing_status: string[];
	anime_season: string[];
	genre_name: string[];
	studio_name: string[];
	original_source: string[];
	score_min: number | null;
	score_max: number | null;
	scored_by_min: number | null;
	scored_by_max: number | null;
	episodes_min: number | null;
	episodes_max: number | null;
	duration_per_episode_min: number | null;
	duration_per_episode_max: number | null;
	total_watch_time_min: number | null;
	total_watch_time_max: number | null;
}

// Media detail
export interface MediaSibling {
	uuid: string;
	title: string;
	name_eng: string | null;
	name_jap: string | null;
	cover_image: string | null;
	media_type: string;
	relation_type: string;
	episodes: number | null;
	airing_status: string;
	anime_season_name: string | null;
	anime_season_year: number | null;
}

export interface MediaDetail extends MediaConnected {
	/** "Top N%" rank of this media's confidence-weighted MAL score among all
	 * scored media in the catalog (null when unscored). */
	score_top_percent: number | null;
	sibling_media: MediaSibling[];
	/** Insertion index for the "you are here" marker in the chronological
	 * sibling order. 0 = current media precedes every sibling, sibling_media.length = trails all. */
	current_position: number;
}

// Rating attribute enums
export type Pace = 'slow' | 'normal' | 'fast';
export type AnimationQuality = 'low' | 'normal' | 'good' | 'very_good';
export type ThreeDAnimation = 'none' | 'rare' | 'medium' | 'heavy';
export type WatchedFormat = 'sub' | 'dub' | 'both';
export type FanService = 'none' | 'rare' | 'medium' | 'heavy';
export type DialogueQuality = 'flat' | 'normal' | 'deep';
export type CharacterDepth = 'flat' | 'normal' | 'complex';
export type EndingType = 'open' | 'closed' | 'cliffhanger' | 'not_applicable';
export type EndingQuality = 'unsatisfying' | 'neutral' | 'satisfying' | 'very_satisfying' | 'not_applicable';
export type StoryQuality = 'weak' | 'average' | 'good' | 'outstanding';
export type Originality = 'conventional' | 'unique' | 'experimental';
export type WatchStatus = 'completed' | 'on_hold' | 'dropped';

/** Watch-status options for the rating selector + display badges (single source of truth). */
export const WATCH_STATUS_OPTIONS: { value: WatchStatus; label: string }[] = [
	{ value: 'completed', label: 'Completed' },
	{ value: 'on_hold', label: 'On Hold' },
	{ value: 'dropped', label: 'Dropped' },
];

// Ratings
export interface RatingOut {
	uuid: string;
	rating: number;
	watch_status: WatchStatus;
	watched_count: number;
	episodes_watched: number | null;
	note: string | null;
	media_uuid: string;
	media_title: string;
	media_cover_image: string | null;
	anime_uuid: string;
	anime_title: string;
	pace: Pace | null;
	animation_quality: AnimationQuality | null;
	has_3d_animation: ThreeDAnimation | null;
	watched_format: WatchedFormat | null;
	fan_service: FanService | null;
	dialogue_quality: DialogueQuality | null;
	character_depth: CharacterDepth | null;
	ending_type: EndingType | null;
	ending_quality: EndingQuality | null;
	story_quality: StoryQuality | null;
	originality: Originality | null;
	created_at: string;
	modified_at: string;
}

/** GET /ratings/media — the caller's rating, null when unrated. */
export interface MediaRating {
	rating: RatingOut | null;
}

// Compact rating projection (GET /ratings/scores). Two consumers, one fetch:
// (1) the rating-consistency helper — ships the comparison inputs (anime_uuid,
// genres, studios, age) + the 11 attribute fields so selection + tiebreak run
// client-side; (2) the /ratings page (list + statistics) — adds the anime cover,
// MAL score/votes (You-vs-MAL alignment), watch-time + season-year (watch-time
// stats), and created_at (ratings-over-time timeline). All derived client-side.
export interface RatingScoreItem {
	media_uuid: string;
	anime_uuid: string;
	media_title: string;
	media_name_eng: string | null;
	media_name_jap: string | null;
	anime_title: string;
	anime_name_eng: string | null;
	anime_name_jap: string | null;
	media_cover_image: string | null;
	anime_cover_image: string | null;
	rating: number;
	watch_status: WatchStatus;
	episodes_watched: number | null;
	age_rating_numeric: number | null;
	original_source: string | null;
	genres: string[];
	studios: string[];
	mal_score: number | null;
	scored_by: number;
	episodes: number | null;
	// Per-episode runtime; actual watched time = episodes_watched × duration_seconds.
	duration_seconds: number | null;
	anime_season_name: string | null;
	anime_season_year: number | null;
	relation_type: string;
	pace: Pace | null;
	animation_quality: AnimationQuality | null;
	has_3d_animation: ThreeDAnimation | null;
	watched_format: WatchedFormat | null;
	fan_service: FanService | null;
	dialogue_quality: DialogueQuality | null;
	character_depth: CharacterDepth | null;
	ending_type: EndingType | null;
	ending_quality: EndingQuality | null;
	story_quality: StoryQuality | null;
	originality: Originality | null;
	created_at: string;
	modified_at: string;
}

export interface RatingCreate {
	rating: number;
	watch_status?: WatchStatus;
	episodes_watched?: number | null;
	note?: string | null;
	pace?: Pace | null;
	animation_quality?: AnimationQuality | null;
	has_3d_animation?: ThreeDAnimation | null;
	watched_format?: WatchedFormat | null;
	fan_service?: FanService | null;
	dialogue_quality?: DialogueQuality | null;
	character_depth?: CharacterDepth | null;
	ending_type?: EndingType | null;
	ending_quality?: EndingQuality | null;
	story_quality?: StoryQuality | null;
	originality?: Originality | null;
}

/** Read a dynamic attribute key from a rating object (needed because attribute keys are iterated at runtime). */
export function getRatingAttr(obj: RatingOut | RatingCreate | RatingScoreItem, key: string): string | null {
	return (obj as unknown as Record<string, string | null>)[key] ?? null;
}

/**
 * True when an attribute value is a real rating, not unset or the auto-set
 * `not_applicable` sentinel (set on on_hold/dropped ratings whose ending wasn't
 * reached). Single source of truth for "count this attribute as rated" — used by
 * the per-rating card display, the distribution bars, and the overview gate so the
 * radar/bars/badges all agree.
 *
 * A type predicate, so a guarded branch also gets the value narrowed to `string`. Only the
 * TRUE branch narrows soundly — a false result does NOT mean `null`, since the
 * `not_applicable` sentinel is a string too.
 */
export function isAttrRated(value: string | null): value is string {
	return value !== null && value !== 'not_applicable';
}

/** Maps each rating attribute to its display label and possible values. */
export const RATING_ATTRIBUTE_OPTIONS: Record<string, { label: string; options: { value: string; label: string }[] }> = {
	pace: { label: 'Pace', options: [{ value: 'slow', label: 'Slow' }, { value: 'normal', label: 'Normal' }, { value: 'fast', label: 'Fast' }] },
	animation_quality: { label: 'Animation Quality', options: [{ value: 'low', label: 'Low' }, { value: 'normal', label: 'Normal' }, { value: 'good', label: 'Good' }, { value: 'very_good', label: 'Very Good' }] },
	has_3d_animation: { label: '3D Animation', options: [{ value: 'none', label: 'None' }, { value: 'rare', label: 'Rare' }, { value: 'medium', label: 'Medium' }, { value: 'heavy', label: 'Heavy' }] },
	watched_format: { label: 'Watched Format', options: [{ value: 'sub', label: 'Sub' }, { value: 'dub', label: 'Dub' }, { value: 'both', label: 'Both' }] },
	fan_service: { label: 'Fan Service', options: [{ value: 'none', label: 'None' }, { value: 'rare', label: 'Rare' }, { value: 'medium', label: 'Medium' }, { value: 'heavy', label: 'Heavy' }] },
	dialogue_quality: { label: 'Dialogue Quality', options: [{ value: 'flat', label: 'Flat' }, { value: 'normal', label: 'Normal' }, { value: 'deep', label: 'Deep' }] },
	character_depth: { label: 'Character Depth', options: [{ value: 'flat', label: 'Flat' }, { value: 'normal', label: 'Normal' }, { value: 'complex', label: 'Complex' }] },
	ending_type: { label: 'Ending Type', options: [{ value: 'open', label: 'Open' }, { value: 'closed', label: 'Closed' }, { value: 'cliffhanger', label: 'Cliffhanger' }, { value: 'not_applicable', label: 'Not Applicable' }] },
	ending_quality: { label: 'Ending Quality', options: [{ value: 'unsatisfying', label: 'Unsatisfying' }, { value: 'neutral', label: 'Neutral' }, { value: 'satisfying', label: 'Satisfying' }, { value: 'very_satisfying', label: 'Very Satisfying' }, { value: 'not_applicable', label: 'Not Applicable' }] },
	story_quality: { label: 'Story Quality', options: [{ value: 'weak', label: 'Weak' }, { value: 'average', label: 'Average' }, { value: 'good', label: 'Good' }, { value: 'outstanding', label: 'Outstanding' }] },
	originality: { label: 'Originality', options: [{ value: 'conventional', label: 'Conventional' }, { value: 'unique', label: 'Unique' }, { value: 'experimental', label: 'Experimental' }] },
};

// Anime search result (aggregated)
export interface RelationTypeSummary {
	relation_type: string;
	count: number;
}

export interface MediaTypeSummary {
	media_type: string;
	count: number;
}

/** Shared aggregated fields for anime search results and detail views. */
export interface AnimeAggregatedBase {
	uuid: string;
	title: string;
	name_eng: string | null;
	name_jap: string | null;
	cover_image: string | null;
	/** MAL score/votes over the anime's main entries only (Main + AlternativeVersion);
	 * side stories & recaps are excluded. total_episodes/watch_time/media_count below
	 * still span all media. */
	avg_score: number | null;
	avg_scored_by: number;
	total_episodes: number | null;
	total_watch_time: number | null;
	media_count: number;
	relation_types: RelationTypeSummary[];
	media_types: MediaTypeSummary[];
	genres: string[];
	studios: string[];
	original_sources: string[];
	season_start: string | null;
	season_end: string | null;
	airing_status: string;
	has_upcoming: boolean;
	age_rating_numeric: number | null;
	is_finished: boolean;
}

export interface AnimeSearchResult extends AnimeAggregatedBase, SortValues {
	/** Notes search only: the caller's note that best matches the query. */
	matched_note?: string | null;
	/** Beside an `announced_type` only: `media_types` over the main story alone. */
	main_story_types: MediaTypeSummary[];
}

// Anime detail
export interface AnimeMediaItem {
	uuid: string;
	title: string;
	name_eng: string | null;
	name_jap: string | null;
	cover_image: string | null;
	media_type: string;
	relation_type: string;
	score: number | null;
	scored_by: number;
	episodes: number | null;
	airing_status: string;
	aired_from: string | null;
	aired_to: string | null;
	aired_to_year: number | null;
	anime_season_name: string | null;
	anime_season_year: number | null;
	total_watch_time: number | null;
	age_rating_numeric: number | null;
	genres: string[];
	studios: string[];
}

export interface AnimeDetail extends AnimeAggregatedBase {
	other_names: string[];
	description: string | null;
	/** "Top N%" rank of this anime's confidence-weighted MAL score among all
	 * scored anime in the catalog (null when unscored). The score is computed
	 * over the anime's main entries only (Main + AlternativeVersion), matching
	 * avg_score / avg_scored_by. */
	score_top_percent: number | null;
	media: AnimeMediaItem[];
}

// Galaxy map (GET /browse/galaxy) and a star's neighbours — docs/features/galaxy.md
export interface GalaxySector {
	uuid: string;
	number: number;
	name: string;
	x: number;
	y: number;
}

export interface GalaxyRegion extends GalaxySector {
	sector: number;
}

export interface GalaxyAnime {
	anime_uuid: string;
	title: string;
	name_eng: string | null;
	name_jap: string | null;
	cover_image: string | null;
	score: number | null;
	year: number | null;
}

export interface GalaxyStar extends GalaxyAnime {
	x: number;
	y: number;
	sector: number;
	region: number;
	between: boolean;
	trained: boolean;
	genres: string[];
	/** The "Top N%" badge. */
	top_percent: number | null;
}

export interface GalaxyMap {
	fitted_at: string | null;
	sectors: GalaxySector[];
	regions: GalaxyRegion[];
	stars: GalaxyStar[];
}

/** One thing a neighbour shares with the anime asked about. */
export interface GalaxyShared {
	kind: 'synopsis' | 'genre' | 'studio' | 'source' | 'format';
	/** The genre, studio, source or format; null for the synopsis. */
	name: string | null;
	/** How often two anime on the map share it by chance, 0–1. */
	chance: number;
}

export interface GalaxyNeighbour extends GalaxyAnime {
	/** Rarest first, already cut to the few worth showing. */
	shared: GalaxyShared[];
}

// Search token (POST /filters/create-token)
export interface SearchTokenResponse {
	token: string;
}

// User Settings
/** Preferred title language — the input to `resolveTitle`/`resolveSubtitles`. */
export type NameLanguage = 'english' | 'japanese' | 'romaji';

/** The hot level (`user_settings.HotSetting`): docs/features/recommender.md, "The hot tier". */
export type HotSetting = 'all' | 'airing' | 'finale_7_days' | 'finale_3_days' | 'finale_1_day' | 'none';

export interface UserSettings {
	theme: ThemeKey;
	name_language: NameLanguage;
	default_search_view: 'anime' | 'media';
	rating_step: '0.5' | '0.25' | '0.1' | '0.01';
	spoiler_level: 'off' | 'blur' | 'hide';
	recommend_hot: HotSetting;
}

export type UserSettingsUpdate = Partial<UserSettings>;

/** `/ratings/history-start` (`HistoryStart` in rating_schema.py). */
export interface HistoryStart {
	detected: string | null;
	chosen: string | null;
	ratings: HistoryStartRating[];
}

export interface HistoryStartRating {
	uuid: string;
	title: string;
	name_eng: string | null;
	name_jap: string | null;
	cover_image: string | null;
	/** When it was rated: a timestamp. */
	at: string;
}

// Spoiler visibility
export interface SpoilerVisibility {
	visible_media_uuids: string[];
}

// --- Watchlist (v0.15.0) ---

export interface Tag {
	uuid: string;
	name: string;
	color: string;
	is_default: boolean;
	entry_count: number; // watchlist entries under this tag (media)
	anime_count: number; // distinct anime among them (drives the removal guard)
	created_at: string;
	modified_at: string;
}

export interface TagMini {
	uuid: string;
	name: string;
	color: string;
}

export interface WatchlistOut {
	uuid: string;
	priority: number;
	note: string | null;
	tag: TagMini;
	media_uuid: string;
	media_title: string;
	media_cover_image: string | null;
	anime_uuid: string;
	anime_title: string;
	created_at: string;
	modified_at: string;
}

/** GET /watchlist/media — the caller's entry, null when not watchlisted. */
export interface MediaWatchlistEntry {
	entry: WatchlistOut | null;
}

/** GET /watchlist/anime — an anime's entries plus the media a
 *  bulk note over that selection lands on. Read the target; never re-derive it (the
 *  backend owns that rule). */
export interface WatchlistAnimeEntries {
	entries: WatchlistOut[];
	note_target_media_uuid: string;
}

// Wide projection (GET /watchlist/items) — the overview page's single fetch;
// list + grid both derive from it client-side.
export interface WatchlistItem {
	uuid: string;
	media_uuid: string;
	anime_uuid: string;
	media_title: string;
	media_name_eng: string | null;
	media_name_jap: string | null;
	anime_title: string;
	anime_name_eng: string | null;
	anime_name_jap: string | null;
	media_cover_image: string | null;
	anime_cover_image: string | null;
	priority: number;
	note: string | null;
	tag_uuid: string;
	tag_name: string;
	tag_color: string;
	relation_type: string;
	anime_season_name: string | null;
	anime_season_year: number | null;
	mal_id: number;
	// Readiness inputs — `utils/watchlistReady` is the only reader. The franchise pair is
	// per-anime (identical on every entry of one anime) and covers main-story media the
	// user never watchlisted, which is why it can't be derived from these entries.
	airing_status: string;
	watch_status: WatchStatus | null;
	franchise_airing: boolean;
	/** `year * 10 + season rank` of the earliest announced season the franchise waits for. */
	franchise_upcoming_key: number | null;
	genres: string[];
	studios: string[];
	original_source: string | null;
	total_watch_time: number | null;
	added_at: string;
	modified_at: string;
}

// The icon-state set: every watchlisted media + its tag, so the bookmark can render
// in the tag's color everywhere it appears.
export interface WatchlistMediaTag {
	media_uuid: string;
	anime_uuid: string;
	tag_uuid: string;
	tag_name: string;
	tag_color: string;
	priority: number;
	added_at: string;
}

export interface WatchlistMediaTags {
	entries: WatchlistMediaTag[];
}

// Admin — Story completion
export interface FinishedAnimeItem {
	uuid: string;
	title: string;
	name_eng: string | null;
	name_jap: string | null;
	cover_image: string | null;
	marked_by_username: string | null;
	marked_at: string;
}

// Admin — Merge candidates
export interface MergeCandidateAnimeSummary {
	uuid: string;
	title: string;
	name_eng: string | null;
	name_jap: string | null;
	media_count: number;
	studios: string[];
	earliest_year: number | null;
	earliest_aired_from: string | null;
	rating_count: number;
}

export interface PendingReclassification {
	media_uuid: string;
	title: string;
	name_eng: string | null;
	name_jap: string | null;
	old_relation_type: string;
	new_relation_type: string;
}

export interface FollowingSplitMember {
	media_uuid: string;
	title: string;
	name_eng: string | null;
	name_jap: string | null;
	/** The side of the pair it is on now. */
	anime_uuid: string;
}

/** The split candidate a merge would raise. */
export interface FollowingSplit {
	/** One list per new anime. */
	clusters: FollowingSplitMember[][];
	/** The sides whose keeping raises it. */
	raised_if_kept: string[];
}

export interface MergeCandidateListItem {
	uuid: string;
	similarity_score: number;
	detected_by: string;
	created_at: string;
	/** Set only in the dismissed-decisions list; null for pending rows. */
	dismissed_at: string | null;
	anime_a: MergeCandidateAnimeSummary;
	anime_b: MergeCandidateAnimeSummary;
	pending_reclassifications: PendingReclassification[];
	/** Null where the merged anime holds no separate series, and in the dismissed list. */
	following_split: FollowingSplit | null;
}

/** What re-running detection answers, on every curation queue. */
export interface BackfillResult {
	inserted: number;
}

// Admin — Split candidates
export interface SplitClusterMember {
	media_uuid: string;
	mal_id: number;
	title: string;
	name_eng: string | null;
	name_jap: string | null;
	media_type: string;
	relation_type: string;
}

export interface SplitClusterPreview {
	suggested_anchor_mal_id: number;
	members: SplitClusterMember[];
	substance_member_mal_ids: number[];
	// (source_mal_id, target_mal_id, normalized_relation) tuples
	bridge_edges: [number, number, string][];
}

export interface SplitCandidateListItem {
	uuid: string;
	detected_by: string;
	created_at: string;
	/** Set only in the dismissed-decisions list; null for pending rows. */
	dismissed_at: string | null;
	source_anime: MergeCandidateAnimeSummary;
	clusters: SplitClusterPreview[];
}

export interface SplitResult {
	surviving_anime_uuid: string;
	new_anime_uuids: string[];
}

// Admin — Delete candidates
/** One row in the Delete Candidates queue. Unlike its merge/split siblings this
 *  describes a MEDIA, not an anime, and every field is a verdict the backend
 *  computed — the card renders it and must not re-derive it. */
export interface DeleteCandidateListItem {
	uuid: string;
	/** "sweep_404" (MAL deleted the entry) or "low_signal" (never gained traction). */
	detected_by: string;
	created_at: string;
	/** Set only in the dismissed-decisions list; null for pending rows. */
	dismissed_at: string | null;
	/** Identity snapshot — survives the deletion this row records. */
	mal_id: number;
	title: string;
	name_eng: string | null;
	name_jap: string | null;
	/** Null once the media has been deleted, which is what tells the card
	 *  there is nothing left to link to. */
	media_uuid: string | null;
	anime_title: string | null;
	/** Franchise size. 1 means deleting this media deletes the anime too. */
	anime_media_count: number;
	/** Null on a sweep_404 row — the entry is gone upstream, so its last-known
	 *  vote count would only mislead. */
	scored_by: number | null;
	media_type: string | null;
	/** What users lose. Both cascade on media deletion with nothing else warning. */
	rating_count: number;
	watchlist_count: number;
}

// Admin — Registration tokens
export interface RegistrationTokenListItem {
	uuid: string;
	token: string;
	role: string;
	status: 'active' | 'used' | 'expired';
	created_by: string;
	created_at: string;
	expires_on: string;
	used_by: string | null;
	used_at: string | null;
}

// Jobs (content pipeline)
export type JobKind =
	| 'user_scrape'
	| 'update_sweep'
	| 'seasonal_sweep'
	| 'upcoming_sweep'
	| 'backup'
	| 'restore'
	| 'galaxy_rebuild'
	| 'recommender_refresh';
export type JobStatus = 'queued' | 'running' | 'succeeded' | 'failed';

// Mirrors backend `job_worker.ERROR_CATEGORY_*`. Keep both sides in sync —
// the union is the compile-time contract that catches drift.
export type JobErrorCategory = 'upstream_outage' | 'backup_disk_full' | 'backup_corrupt';

export interface JobResultSummary {
	retryable?: boolean;
	error_category?: JobErrorCategory;
	[key: string]: unknown;
}

// Backup dispatcher stamps these into result_summary on success. Typed as a
// supertype of JobResultSummary so the bell can read fields directly via `?.`
// without a runtime guard (Job.result_summary is still typed JobResultSummary).
export interface BackupResultSummary extends JobResultSummary {
	filename?: string;
	size_bytes?: number;
	integrity?: BackupIntegrity;
	source?: BackupSource;
	deduped_against?: string | null;
}

// A restore names the dump it READ (plus the snapshot it took first), so it shares
// no key with BackupResultSummary above — naming the shape is what keeps a reader
// from reaching for `filename` and silently getting nothing.
export interface RestoreResultSummary extends JobResultSummary {
	restored_from?: string;
	pre_restore_snapshot?: string | null;
}

// Shapes: `recommender_dispatcher._summary` and `_failure`.
export interface RecommenderRefreshFailure {
	user_uuid: string;
	error: string;
	at: string;
}

export interface RecommenderRefreshSummary extends JobResultSummary {
	users?: number;
	refreshed?: number;
	failed_users?: RecommenderRefreshFailure[];
	// v2+: the audit (`recommender_audit.summarize`).
	drift?: RecommenderDrift;
	priors?: RecommenderPriors;
	watch_through?: RecommenderWatchThrough;
}

// The audit's figures mirror admin_schema.py's Drift*, Prior* and Recommender* models; the field
// notes live there.
export interface RecommenderDriftStat {
	median: number;
	worst: number;
}

export interface RecommenderDriftGroup {
	users: number;
	turnover: RecommenderDriftStat | null;
	verdict_changes: RecommenderDriftStat | null;
	rbo: RecommenderDriftStat | null;
}

export interface RecommenderDrift {
	unknown: number;
	quiet: RecommenderDriftGroup;
	active: RecommenderDriftGroup;
}

export interface RecommenderPriorCheck {
	prior: number | null;
	pooled: number | null;
	own: { min: number; max: number } | null;
	users: number;
}

export interface RecommenderPriorClass extends RecommenderPriorCheck {
	factor: string;
	label: string;
	written: number[];
}

export interface RecommenderPriors {
	classes: RecommenderPriorClass[];
	binge: RecommenderPriorCheck;
}

export interface RecommenderWatchThrough {
	users: number;
	picks: number;
	offered: number;
	positions: Record<string, number>;
	families: Record<RecommendationFamily, number>;
}

export interface RecommenderNight {
	job_uuid: string;
	finished_at: string;
	drift: RecommenderDrift;
}

export interface AdminRecommenderOverview {
	trend: RecommenderNight[];
	latest: {
		watch_through: RecommenderWatchThrough;
		priors: RecommenderPriors;
	} | null;
}

export interface GalaxyRebuildSummary extends JobResultSummary {
	trained?: number;
	predicted?: number;
	sectors?: number;
	regions?: number;
	between_share?: number;
	names_carried?: number;
	// v2+: the hand names no new group matched, each with the new groups holding at least
	// `DROPPED_SHARE` (galaxy_compute) of its old members, largest share first.
	names_dropped?: {
		name: string;
		level: 'sector' | 'region';
		went_to: { number: number; label: string; share: number }[];
	}[];
	// Only on a refit: how far the median star moved, as a share of the map's span.
	median_movement?: number | null;
}

// One field's before/after on the update_sweep detail page. `old`/`new`
// are typed `unknown` because the JSONB store erases types — the
// renderer narrows per field.
export interface UpdateSweepFieldChange {
	field: string;
	old: unknown;
	new: unknown;
}

export interface UpdateSweepMediaChange {
	anime_id: number;
	anime_uuid: string;
	anime_title: string;
	// name_eng / name_jap are optional so the detail page can fall back
	// to the romaji title for v2 rows scraped before the name-language
	// addition (or media rows MAL never emitted alt-titles for).
	anime_name_eng?: string | null;
	anime_name_jap?: string | null;
	media_id: number;
	media_uuid: string;
	media_mal_id: number;
	media_title: string;
	media_name_eng?: string | null;
	media_name_jap?: string | null;
	media_relation_type: string;
	dynamic: UpdateSweepFieldChange[];
	static: UpdateSweepFieldChange[];
	genre_drift: UpdateSweepM2MDrift | null;
	studio_drift: UpdateSweepM2MDrift | null;
	// v10+: MAL codes with no enum member — `old` is the stored value, `new` the
	// raw code that was NOT written. Static-field changes in every respect but that.
	unknown_mal_values?: UpdateSweepFieldChange[];
}

// Shape the genre/studio drift detector emits per-media. Mirrors the
// backend's `_emit_drift_report` plain dict.
//
// `kind` literal union covers both v2 (pre-v0.14.5) and v3+ vocabularies
// so the frontend renders historical rows correctly:
//   v2 (sweep job version 2): additions_applied, additions_unknown,
//     removal_or_replacement, any_change — most kinds meant "logged but
//     not applied".
//   v3 (sweep job version ≥ 3, post-v0.14.5): applied,
//     applied_with_unknowns — all drift now applies; the only "not
//     applied" subset is unknown genre tags awaiting seeder updates.
export interface UpdateSweepM2MDrift {
	field: 'genres' | 'studios';
	media_mal_id: number;
	media_title: string;
	kind:
		| 'applied'
		| 'applied_with_unknowns'
		| 'additions_applied'
		| 'additions_unknown'
		| 'removal_or_replacement'
		| 'any_change';
	old: string[];
	new: string[];
	unknown_tags: string[];
}

export interface UpdateSweepUmbrellaReclassified {
	mal_id: number;
	old: string;
	new: string;
}

export interface UpdateSweepUmbrellaChange {
	anime_id: number;
	anime_uuid: string;
	anime_title: string;
	anime_name_eng?: string | null;
	anime_name_jap?: string | null;
	fields: UpdateSweepFieldChange[];
	anchor_changed: boolean;
	old_anchor_mal_id: number;
	new_anchor_mal_id: number;
	embedding_regenerated: boolean;
	reclassified: UpdateSweepUmbrellaReclassified[];
}

export interface UpdateSweepCounters {
	// v2–v4: anime-grained refresh count. Dropped in v5 (renamed →
	// media_refreshed) since the work unit is now the media row.
	anime_refreshed?: number;
	// v5+: individual media refreshed (the headline workload), distinct
	// anime touched, and media that were present in a touched umbrella but
	// not individually due (the work the media-level selection avoided).
	media_refreshed?: number;
	anime_touched?: number;
	media_skipped_fresh?: number;
	// v2–v4 only: per-anime rollups. Dropped in v5 — media_with_* below
	// carries the signal now.
	anime_with_dynamic_changes?: number;
	anime_with_static_changes?: number;
	media_with_dynamic_changes: number;
	media_with_static_changes: number;
	umbrella_reclassed: number;
	probe_succeeded: number;
	probe_failed: number;
	probe_attached_anime_count: number;
	// v6+: media-grained total of media the relations probe attached this run
	// (probe_attached_anime_count is anime-grained). Pre-v6 rows omit it.
	probe_attached_media_count?: number;
	// v3+: Studio rows deleted at sweep end because drift removals left
	// them with no media links. v2 rows omit it (renders as 0).
	orphaned_studios_removed?: number;
	// v4+: anime selected but skipped because step-1 refresh raised. Pre-v4
	// rows omit it — render "—" (not tracked), NOT 0 (which would falsely
	// claim zero failures on sweeps that never recorded them).
	step1_failed?: number;
	// v7+: anime deleted mid-sweep because MAL flipped them to Hentai. Pre-v7
	// rows omit it (renders as 0, no tint).
	hentai_removed_count?: number;
}

// One step-1 refresh that raised and was skipped (v4+ update_sweep).
export interface UpdateSweepStep1Failure {
	anime_uuid: string;
	title: string;
	// name_eng / name_jap (v6+) so the detail page can render the title in the
	// admin's name language via resolveTitle; pre-v6 rows omit them (falls back
	// to the romaji title).
	name_eng?: string | null;
	name_jap?: string | null;
	error_category: string | null;
	error_message: string;
	// v8 rows only, and only on a 404 — the media MAL deleted. Those rows record
	// a 404 as a refresh failure, so the identity rides the failure entry; v9+
	// rows carry it in `gone_upstream` instead. Absent on every probe failure.
	gone_media_mal_id?: number | null;
}

// One step-2 relations probe that raised and was skipped (v5+ update_sweep).
// Identical shape to UpdateSweepStep1Failure.
export type UpdateSweepProbeFailure = UpdateSweepStep1Failure;

// One anime the step-2 relations probe attached media to (v6+ update_sweep),
// with the new media listed so the detail page can link each back to its
// source anime.
export interface UpdateSweepProbeAttached {
	anime_uuid: string;
	title: string;
	name_eng?: string | null;
	name_jap?: string | null;
	media: { media_uuid: string; title: string; name_eng?: string | null; name_jap?: string | null }[];
}

// One anime deleted mid-sweep because MAL flipped it to Hentai (v7+
// update_sweep). The anime + its media are gone; mal_ids were blacklisted so
// a later probe/search can't re-add them. No uuid link target (deleted).
export interface UpdateSweepHentaiRemoved {
	anime_uuid: string;
	title: string;
	name_eng?: string | null;
	name_jap?: string | null;
	mal_ids: number[];
}

// One media MAL 404'd mid-sweep (v9+ update_sweep) — deleted upstream, so the
// sweep stamped its refresh clock and queued it for the admin instead of
// retrying nightly. Nothing is deleted: `candidate_raised` is false when an
// admin had already dismissed this mal_id. Carries its parent anime's identity
// so the card can name the franchise without a second fetch.
export interface UpdateSweepGoneUpstream {
	anime_uuid: string;
	anime_title: string;
	anime_name_eng?: string | null;
	anime_name_jap?: string | null;
	media_uuid: string;
	media_title: string;
	media_name_eng?: string | null;
	media_name_jap?: string | null;
	media_mal_id: number;
	candidate_raised: boolean;
}

// update_sweep result_summary v2+ shape. v1 rows omit these fields
// entirely — renderers must check `row.version >= 2` before reading.
// `unknown_genre_tags` is v3+; v2 rows don't carry it (the Jobs Log
// tint just won't fire for those historical sweeps). `step1_failures`
// is v4+; `probe_failures` is v5+.
export interface UpdateSweepResultSummary extends JobResultSummary {
	counters?: UpdateSweepCounters;
	media_changes?: UpdateSweepMediaChange[];
	anime_umbrella_changes?: UpdateSweepUmbrellaChange[];
	unknown_genre_tags?: string[];
	step1_failures?: UpdateSweepStep1Failure[];
	probe_failures?: UpdateSweepProbeFailure[];
	// v6+: anime the relations probe attached new media to this run.
	probe_attached_anime?: UpdateSweepProbeAttached[];
	// v7+: anime deleted this sweep for flipping to Hentai.
	hentai_removed?: UpdateSweepHentaiRemoved[];
	// v9+: media MAL 404'd this sweep. Pre-v9 rows carried these on the
	// matching `step1_failures[]` entry instead.
	gone_upstream?: UpdateSweepGoneUpstream[];
	// v10+: unmapped MAL codes as "column: code", deduplicated across media.
	unknown_mal_values?: string[];
	merge_detect_failed?: boolean;
	cache_recompute_failed?: boolean;
}

export interface Job {
	uuid: string;
	kind: JobKind;
	// Per-kind result_summary schema version (registered in
	// `app/core/job_versions.py`). Renderers switch on `(kind, version)`
	// so historical rows keep parsing while we evolve newer payloads.
	version: number;
	status: JobStatus;
	payload: Record<string, unknown>;
	stage: string | null;
	items_total: number | null;
	items_done: number;
	result_summary: JobResultSummary | null;
	error_message: string | null;
	created_at: string;
	started_at: string | null;
	finished_at: string | null;
}

// Admin — Backups
export type BackupIntegrity = 'ok' | 'corrupt' | 'unknown';
// `integrity` composed with `schema_current` — "is this restorable right now".
// Derived server-side so the card, the sort and the startup self-heal can't reach
// different conclusions; see app/schemas/backup_schema.py::BackupStatus.
export type BackupStatus = 'corrupt' | 'outdated' | 'unknown' | 'ok';
export type BackupSource = 'manual' | 'cron' | 'pre_restore' | 'upload';

/** GET /admin/backups — the rows plus the live schema revision each row's
 * `status` was judged against. An envelope because `db_revision` is one
 * process-global fact, not a per-dump one. */
export interface BackupListResponse {
	db_revision: string | null;
	backups: BackupMetadata[];
}

export interface BackupMetadata {
	filename: string;
	size_bytes: number;
	// The Alembic revision the DUMP carries (read from its own alembic_version
	// table). null for dumps predating the feature, or a rebuilt sidecar.
	alembic_revision?: string | null;
	// Whether that revision matches the live DB's. Derived server-side per
	// listing. null = unknown — deliberately distinct from false, which means
	// restoring this dump would roll the schema back.
	schema_current?: boolean | null;
	// The composite verdict to render and sort by. Server-derived.
	status: BackupStatus;
	created_at: string;
	integrity: BackupIntegrity;
	source: BackupSource;
	content_hash?: string | null;
	is_current?: boolean;
	// Admin display name; non-empty pins the dump against auto-retention.
	name?: string | null;
	// Pre-restore snapshot: filename of the backup restored right after it.
	restored_to?: string | null;
	// Stamped on the current row: the pre-restore snapshot it superseded.
	previous_state?: string | null;
}

// Admin Overview stats — aggregate counts shown on the Overview tab
export interface AdminCatalogStats {
	anime_count: number;
	media_count: number;
	anime_added_7d: number;
	media_added_7d: number;
}

export interface AdminJobKindStats {
	kind: JobKind;
	// How far back this kind's counts reach. Render it; never assume a
	// window shared with the other kinds.
	window_days: number;
	succeeded: number;
	failed: number;
	retryable_failed: number;
}

export interface AdminJobsStats {
	by_kind: AdminJobKindStats[];
}

export interface AdminActivityStats {
	active_users: number;
	new_ratings: number;
	scrapes_submitted: number;
	watchlist_modifications: number;
}

// All-users watchlist aggregates (no per-user breakdown). Averages are over
// users_with_entries ("per active watchlist user"), 0 when nobody has one.
export interface AdminWatchlistStats {
	total_entries: number;
	total_anime: number;
	users_with_entries: number;
	avg_entries_per_user: number;
	total_custom_lists: number;
	avg_custom_lists_per_user: number;
}

// Mutually-exclusive cycle-membership bucket counts in priority cascade
// — sum equals total anime count, so the card can render each bucket as a
// share. Membership (not due-ness): counts stay stable across sweeps.
export interface AdminSweepTierBreakdown {
	airing_now: number;
	stabilizing: number;
	// Per-check breakdown of the stabilizing total (JSON object keys are
	// strings: "0", "1", … up to SWEEP_STABILIZE_THRESHOLD-1).
	stabilizing_by_check: Record<string, number>;
	weekly_cycle: number;
	long_cycle: number;
	archival_cycle: number;
}

export interface AdminOverviewStats {
	catalog: AdminCatalogStats;
	jobs: AdminJobsStats;
	activity_7d: AdminActivityStats;
	watchlist: AdminWatchlistStats;
	// `sweep_tiers` = anime cycle-membership; `media_sweep_tiers` = the same
	// cascade at media grain (v0.14.8, refresh selection is media-level).
	// The Overview SweepTiersCard toggles between them.
	sweep_tiers: AdminSweepTierBreakdown;
	media_sweep_tiers: AdminSweepTierBreakdown;
	sweep_media_per_night: number;
	sweep_max_per_run: number;
	recommender: AdminRecommenderOverview;
}

// Admin Jobs Log — paginated all-jobs view with flattened requested_by.
// `parent_job_uuid` is set on seasonal-sweep children so the Jobs Log can
// collapse them under the sweep parent expander.
export interface AdminJobResponse extends Job {
	requested_by_username: string | null;
	parent_job_uuid: string | null;
}

export interface AdminJobsPage {
	items: AdminJobResponse[];
	total: number;
	limit: number;
	offset: number;
}

// Admin bell pinned curation reminder — pending counts only, no detail
export interface CurationPendingCounts {
	merge: number;
	split: number;
	delete: number;
}

// Browse (GET /browse/{page}, /browse/carousels/{key}); params per docs/features/browse.md.
export interface BrowseFilterSet {
	key: string;
	label: string;
	default_on: boolean;
	params: Partial<MediaSearchFilters>;
}

/** A browse page that lays out carousels (`BrowsePage`). */
export type BrowsePageKey = 'home' | 'news' | 'discover';

export interface BrowseCarousel {
	key: string;
	title: string;
	params: Partial<MediaSearchFilters>;
	see_all_limit: number;
	/** Whether its see-all offers a sort; otherwise the carousel's order is shown. */
	sortable: boolean;
	filter_sets: BrowseFilterSet[];
	/** Its page in `PAGE_LAYOUT`; null when no page lays it out. */
	page: BrowsePageKey | null;
}

/** One segment of Discover's wheel; its look is `utils/discoverMoods`'. */
export interface DiscoverMood {
	key: string;
	title: string;
}

/** Today's mood, with its rows top to bottom. */
export interface DiscoverToday {
	mood: string;
	carousels: BrowseCarousel[];
}

export interface DiscoverMoods {
	moods: DiscoverMood[];
	/** Once the caller has spun today — always, for a guest, whose mood the day draws. */
	today: DiscoverToday | null;
}
