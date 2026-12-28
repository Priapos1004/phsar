import type { AnimeSearchResult, MediaSearchResult } from '#lib/types/api.ts';

// Search rows with every required field defaulted, so a test states only the fields it is about.
// The optional ones, what a sort or a notes search adds, stay out unless a test sets them. Shared
// (rules/tests.md, "A cross-file invariant needs an importable form").

/** One anime-view row: a finished, unscored show. */
export function animeHit(overrides: Partial<AnimeSearchResult> = {}): AnimeSearchResult {
	return {
		uuid: 'anime-1',
		title: 'A',
		name_eng: null,
		name_jap: null,
		cover_image: null,
		avg_score: null,
		avg_scored_by: 0,
		total_episodes: null,
		total_watch_time: null,
		media_count: 1,
		relation_types: [],
		media_types: [],
		main_story_types: [],
		genres: [],
		studios: [],
		original_sources: [],
		season_start: null,
		season_end: null,
		airing_status: 'Finished Airing',
		has_upcoming: false,
		age_rating_numeric: null,
		is_finished: false,
		added_at: '2026-01-01T00:00:00Z',
		...overrides,
	};
}

/** One media-view row: a finished, unscored, unrated main season. */
export function mediaHit(overrides: Partial<MediaSearchResult> = {}): MediaSearchResult {
	return {
		uuid: 'media-1',
		mal_id: 1,
		mal_url: 'https://myanimelist.net/anime/1',
		title: 'M',
		name_eng: null,
		name_jap: null,
		other_names: [],
		media_type: 'TV',
		relation_type: 'main',
		age_rating: null,
		age_rating_numeric: null,
		description: null,
		original_source: null,
		cover_image: null,
		score: null,
		scored_by: 0,
		episodes: null,
		anime_season_name: null,
		anime_season_year: null,
		airing_status: 'Finished Airing',
		aired_from: null,
		aired_to: null,
		aired_to_year: null,
		duration: null,
		duration_seconds: null,
		total_watch_time: null,
		genres: [],
		studio: [],
		anime_uuid: 'anime-1',
		anime_title: 'A',
		anime_name_eng: null,
		anime_name_jap: null,
		anime_other_names: [],
		is_rated: false,
		added_at: '2026-01-01T00:00:00Z',
		...overrides,
	};
}
