import logging
from collections import Counter
from collections.abc import Iterable
from datetime import date
from typing import TypedDict
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.daos.anime_dao import AnimeDAO
from app.daos.rating_dao import RatingDAO
from app.daos.recommendation_dao import RecommendationDAO
from app.daos.watchlist_dao import WatchlistDAO
from app.exceptions import AnimeNotFoundByUuidError
from app.models.media import (
    AIRING_STATUS_CURRENTLY_AIRING,
    AIRING_STATUS_FINISHED_AIRING,
    AIRING_STATUS_NOT_YET_AIRED,
    MAIN_STORY_RELATIONS,
    RELATION_SCORE_WEIGHTS,
    SEASON_ORDER,
    Media,
)
from app.models.user_settings import NameLanguage
from app.schemas.anime_schema import (
    AnimeDetail,
    AnimeMediaItem,
    AnimeSearchResult,
    MediaTypeSummary,
    RelationTypeSummary,
)
from app.schemas.media_filter_schema import (
    CatalogueSearchFilters,
    SearchType,
    SortDir,
    SortKey,
)
from app.services.filter_service import (
    chronological_media_key,
    own_scored_ids,
    personal_scope,
    sort_values,
)
from app.services.rating_service import rated_states_by_anime_id
from app.services.recommender_service import ensure_fresh_for, is_row

logger = logging.getLogger(__name__)

anime_dao = AnimeDAO()
rating_dao = RatingDAO()
recommendation_dao = RecommendationDAO()
watchlist_dao = WatchlistDAO()


def _compute_airing_status(statuses: list[str]) -> tuple[str, bool]:
    """Compute a single airing status from a list of per-media statuses.
    Returns (primary_status, has_upcoming).

    The priority Currently → Finished → Not yet aired is also reproduced in
    SQL by `apply_anime_having_filters` so anime-view search filtering
    matches the card the user sees. Keep these two sites in sync."""
    has_current = AIRING_STATUS_CURRENTLY_AIRING in statuses
    has_finished = AIRING_STATUS_FINISHED_AIRING in statuses
    has_upcoming = AIRING_STATUS_NOT_YET_AIRED in statuses

    if has_current:
        primary = AIRING_STATUS_CURRENTLY_AIRING
    elif has_finished:
        primary = AIRING_STATUS_FINISHED_AIRING
    else:
        primary = AIRING_STATUS_NOT_YET_AIRED

    show_upcoming = has_upcoming and (has_current or has_finished)
    return primary, show_upcoming


def _compute_airing_until(media_list: list[Media]) -> date | None:
    """The latest `aired_to` among the media airing right now.

    MAX rather than MIN: with two seasons in flight the badge claims "the airing
    content runs until X", which the earlier date would understate. Usually None
    — MAL leaves `end_date` unset until a finale is announced.

    Kept out of `_compute_anime_aggregates` because that TypedDict is spread into
    `AnimeSearchResult` as well."""
    ends = [
        m.aired_to for m in media_list
        if m.airing_status == AIRING_STATUS_CURRENTLY_AIRING and m.aired_to is not None
    ]
    return max(ends) if ends else None


def _compute_season_range(
    seasons: list[tuple[str, int]],
) -> tuple[str | None, str | None]:
    """Compute start and end season strings from a list of (season_name, year) tuples.
    Returns (start, end) where end is None if same as start."""
    if not seasons:
        return None, None
    sorted_seasons = sorted(seasons, key=lambda s: (s[1], SEASON_ORDER.get(s[0], 0)))
    start = f"{sorted_seasons[0][0]} {sorted_seasons[0][1]}"
    end = f"{sorted_seasons[-1][0]} {sorted_seasons[-1][1]}"
    if start == end:
        return start, None
    return start, end


def most_frequent_first(counts: Counter[str]) -> list[str]:
    """Names by how many of an anime's media carry them, A→Z on a tie — the order that
    puts a franchise's own studio, source or genre ahead of one a spin-off brought in.
    `Counter.most_common` would tie on insertion order, which is media load order.
    A→Z ignores case, as every name sort must (rules/backend.md)."""
    return sorted(counts, key=lambda name: (-counts[name], name.casefold()))


def _media_type_summaries(media: Iterable[Media]) -> list[MediaTypeSummary]:
    counts = Counter(m.media_type.value for m in media)
    return [MediaTypeSummary(media_type=mt, count=c) for mt, c in counts.most_common()]


class AnimeAggregates(TypedDict):
    avg_score: float | None
    avg_scored_by: int
    total_episodes: int | None
    total_watch_time: int | None
    media_count: int
    relation_types: list[RelationTypeSummary]
    media_types: list[MediaTypeSummary]
    genres: list[str]
    studios: list[str]
    original_sources: list[str]
    season_start: str | None
    season_end: str | None
    airing_status: str
    has_upcoming: bool
    age_rating_numeric: int | None


def _compute_anime_aggregates(media_list: list[Media]) -> AnimeAggregates:
    """Compute aggregated metadata from a list of media belonging to one anime.
    Used by both search results and detail page."""
    genre_counts: Counter[str] = Counter()
    studio_counts: Counter[str] = Counter()
    source_counts: Counter[str] = Counter()
    all_statuses: list[str] = []
    all_seasons: list[tuple[str, int]] = []
    relation_type_counts: Counter[str] = Counter()
    # Relation-weighted score accumulators (RELATION_SCORE_WEIGHTS: Main+Alt only).
    # Python twin of search_filters.weighted_mean_score_expr / _votes_expr, so the
    # displayed avg matches the ranking/pill. Only scored, positively-weighted
    # media contribute; empty → unscored.
    score_wsum = 0.0
    votes_wsum = 0.0
    weight_sum = 0.0
    total_episodes = 0
    total_watch_time = 0
    max_age_rating: int | None = None

    for m in media_list:
        genres = [mg.genre.name for mg in m.media_genre if mg.genre is not None]
        studios = [ms.studio.name for ms in m.media_studio if ms.studio is not None]

        for g in genres:
            genre_counts[g] += 1
        studio_counts.update(studios)
        if m.original_source is not None:
            source_counts[m.original_source.value] += 1
        if m.airing_status:
            all_statuses.append(m.airing_status)
        if m.relation_type:
            relation_type_counts[m.relation_type.value] += 1

        if m.anime_season_name and m.anime_season_year:
            all_seasons.append((m.anime_season_name.value, m.anime_season_year))
        if m.score is not None:
            w = RELATION_SCORE_WEIGHTS.get(m.relation_type, 0.0)
            if w > 0:
                score_wsum += w * m.score
                votes_wsum += w * m.scored_by
                weight_sum += w
        if m.episodes:
            total_episodes += m.episodes
        if m.total_watch_time:
            total_watch_time += m.total_watch_time
        if m.age_rating_numeric is not None:
            max_age_rating = max(max_age_rating or 0, m.age_rating_numeric)

    media_count = len(media_list)
    majority_threshold = media_count / 2
    majority_genres = [g for g in most_frequent_first(genre_counts) if genre_counts[g] > majority_threshold]

    airing_status, has_upcoming = _compute_airing_status(all_statuses)
    season_start, season_end = _compute_season_range(all_seasons)

    return {
        "avg_score": round(score_wsum / weight_sum, 2) if weight_sum else None,
        "avg_scored_by": round(votes_wsum / weight_sum) if weight_sum else 0,
        "total_episodes": total_episodes or None,
        "total_watch_time": total_watch_time or None,
        "media_count": media_count,
        "relation_types": [
            RelationTypeSummary(relation_type=rt, count=c)
            for rt, c in relation_type_counts.most_common()
        ],
        "media_types": _media_type_summaries(media_list),
        "genres": majority_genres,
        "studios": most_frequent_first(studio_counts),
        "original_sources": most_frequent_first(source_counts),
        "season_start": season_start,
        "season_end": season_end,
        "airing_status": airing_status,
        "has_upcoming": has_upcoming,
        "age_rating_numeric": max_age_rating,
    }


def _media_to_anime_media_item(m: Media) -> AnimeMediaItem:
    return AnimeMediaItem(
        uuid=m.uuid,
        title=m.title,
        name_eng=m.name_eng,
        name_jap=m.name_jap,
        cover_image=m.cover_image,
        media_type=m.media_type.value,
        relation_type=m.relation_type.value,
        score=m.score,
        scored_by=m.scored_by,
        episodes=m.episodes,
        airing_status=m.airing_status,
        anime_season_name=m.anime_season_name.value if m.anime_season_name else None,
        anime_season_year=m.anime_season_year,
        total_watch_time=m.total_watch_time,
        age_rating_numeric=m.age_rating_numeric,
        genres=sorted((mg.genre.name for mg in m.media_genre if mg.genre is not None), key=str.casefold),
        studios=sorted((ms.studio.name for ms in m.media_studio if ms.studio is not None), key=str.casefold),
    )


def anime_title_texts(anime) -> list[str | None]:
    """Build the list of title texts for embedding generation from an Anime object."""
    return [anime.title, anime.name_eng, anime.name_jap, *(anime.other_names or [])]


async def _personal_anime_scope(
    db: AsyncSession, filters: CatalogueSearchFilters, user_id: int,
) -> tuple[set[int] | None, set[int]]:
    """The caller's personal filters as anime ids to keep and to drop."""
    return personal_scope(
        filters,
        await rated_states_by_anime_id(db, user_id) if filters.rated else {},
        await watchlist_dao.get_listed_ids(db, user_id, per_anime=True) if filters.watchlisted is not None else set(),
        scored=await own_scored_ids(db, filters, user_id, per_anime=True),
        recommended=await recommendation_dao.recommended_ids(db, user_id, per_anime=True) if filters.recommended is not None else set(),
    )


async def matching_anime_uuids(db: AsyncSession, filters: CatalogueSearchFilters, user_id: int) -> list[UUID]:
    await ensure_fresh_for(db, user_id, None, filters)
    include, exclude = await _personal_anime_scope(db, filters, user_id)
    if include is not None and not include:
        return []
    return await anime_dao.matching_anime_uuids(db, filters, include_ids=include, exclude_ids=exclude)


async def anime_ranks(db: AsyncSession, filters: CatalogueSearchFilters, user_id: int, *, sort: SortKey) -> dict[UUID, int]:
    await ensure_fresh_for(db, user_id, sort, filters)
    include, exclude = await _personal_anime_scope(db, filters, user_id)
    if include is not None and not include:
        return {}
    return await anime_dao.anime_ranks(db, filters, include_ids=include, exclude_ids=exclude, sort=sort, user_id=user_id)


async def search_anime_by_query(
    db: AsyncSession,
    query: str,
    filters: CatalogueSearchFilters,
    search_type: SearchType,
    *,
    sort: SortKey,
    sort_dir: SortDir | None,
    name_language: NameLanguage,
    limit: int,
    user_id: int,
) -> list[AnimeSearchResult]:
    await ensure_fresh_for(db, user_id, sort, filters, expose=is_row(query, sort, filters))
    include, exclude = await _personal_anime_scope(db, filters, user_id)
    if include is not None and not include:
        return []
    anime_list = await anime_dao.search_anime_aggregated(
        db=db, query=query, filters=filters, search_type=search_type,
        sort=sort, sort_dir=sort_dir, name_language=name_language, limit=limit,
        user_id=user_id, include_ids=include, exclude_ids=exclude,
    )
    ids = [a.id for a in anime_list]
    notes = await rating_dao.best_note_by_anime_id(
        db, user_id, query, ids,
    ) if query and search_type == SearchType.RATING_NOTES else {}
    shown = await sort_values(db, sort, query, ids, user_id, per_anime=True, name_language=name_language)

    results = []
    for anime in anime_list:
        agg = _compute_anime_aggregates(list(anime.media))
        # Read only beside an announcement, so built only where one is carried.
        main_story = (
            _media_type_summaries(m for m in anime.media if m.relation_type in MAIN_STORY_RELATIONS)
            if shown[anime.id].announced_type else []
        )
        results.append(AnimeSearchResult(
            uuid=anime.uuid,
            title=anime.title,
            name_eng=anime.name_eng,
            name_jap=anime.name_jap,
            cover_image=anime.cover_image,
            is_finished=anime.completion is not None,
            added_at=anime.created_at,
            matched_note=notes.get(anime.id),
            main_story_types=main_story,
            **shown[anime.id].model_dump(),
            **agg,
        ))

    return results


async def get_anime_detail(db: AsyncSession, anime_uuid: UUID) -> AnimeDetail:
    anime = await anime_dao.get_by_uuid_with_all_media(db, anime_uuid)
    if not anime:
        raise AnimeNotFoundByUuidError(str(anime_uuid))

    # Deterministic ordering: by season, then mal_id as tiebreaker. Shared
    # key via chronological_media_key so the timeline chart, related-media
    # carousel, and spoiler frontier all walk the chain in the same order.
    # SeasonType is a str-enum, so the dict lookup inside the helper hashes
    # equivalently whether the column returns the enum or the raw string.
    media_list = sorted(
        anime.media,
        key=lambda m: chronological_media_key(
            m.anime_season_year, m.anime_season_name, m.mal_id,
        ),
    )
    agg = _compute_anime_aggregates(media_list)
    media_items = [_media_to_anime_media_item(m) for m in media_list]
    score_top_percent = await anime_dao.score_top_percent(db, anime.id)

    return AnimeDetail(
        uuid=anime.uuid,
        title=anime.title,
        name_eng=anime.name_eng,
        name_jap=anime.name_jap,
        other_names=anime.other_names or [],
        description=anime.description,
        cover_image=anime.cover_image,
        is_finished=anime.completion is not None,
        score_top_percent=score_top_percent,
        airing_until=_compute_airing_until(media_list),
        media=media_items,
        **agg,
    )
