import type { RatingScoreItem } from '#lib/types/api.ts';

/** One rating of `/ratings/scores`: a completed main season, titled by its ids. Shared
 *  (rules/tests.md, "A cross-file invariant needs an importable form"). */
export function ratingScoreItem(
	o: Partial<RatingScoreItem> & Pick<RatingScoreItem, 'media_uuid' | 'anime_uuid' | 'rating'>,
): RatingScoreItem {
	return {
		media_title: o.media_uuid,
		media_name_eng: null,
		media_name_jap: null,
		anime_title: o.anime_uuid,
		anime_name_eng: null,
		anime_name_jap: null,
		media_cover_image: null,
		anime_cover_image: null,
		watch_status: 'completed',
		episodes_watched: null,
		age_rating_numeric: null,
		genres: [],
		studios: [],
		original_source: null,
		mal_score: null,
		scored_by: 0,
		episodes: null,
		duration_seconds: null,
		anime_season_name: null,
		anime_season_year: null,
		relation_type: 'main',
		pace: null,
		animation_quality: null,
		has_3d_animation: null,
		watched_format: null,
		fan_service: null,
		dialogue_quality: null,
		character_depth: null,
		ending_type: null,
		ending_quality: null,
		story_quality: null,
		originality: null,
		created_at: '2026-01-01T00:00:00Z',
		modified_at: '2026-01-01T00:00:00Z',
		...o,
	};
}
