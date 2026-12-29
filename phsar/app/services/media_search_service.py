import logging
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.daos.media_dao import MediaDAO
from app.daos.rating_dao import RatingDAO
from app.daos.recommendation_dao import RecommendationDAO
from app.daos.watchlist_dao import WatchlistDAO
from app.exceptions import MediaNotFoundError
from app.models.media import Media
from app.models.user_settings import NameLanguage
from app.schemas.media_filter_schema import (
    CatalogueSearchFilters,
    RatedState,
    SearchType,
    SortDir,
    SortKey,
)
from app.schemas.media_schema import MediaDetail, MediaSearchResult, MediaSibling
from app.services.filter_service import (
    chronological_media_key,
    own_scored_ids,
    personal_scope,
    sort_values,
)
from app.services.recommender_service import ensure_fresh_for

logger = logging.getLogger(__name__)

media_dao = MediaDAO()
rating_dao = RatingDAO()
recommendation_dao = RecommendationDAO()
watchlist_dao = WatchlistDAO()


def media_title_texts(media: Media) -> list[str | None]:
    """Build the list of title texts for embedding generation from a Media
    object (parallel to `anime_search_service.anime_title_texts`)."""
    return [media.title, media.name_eng, media.name_jap, *(media.other_names or [])]


def media_to_dict(media: Media) -> dict:
    """Extract media fields into a dict for Pydantic schema construction.
    Flattens ORM relationships (genres, studios, anime) into plain values."""
    return {
        "mal_id": media.mal_id,
        "mal_url": media.mal_url,
        "title": media.title,
        "name_eng": media.name_eng,
        "name_jap": media.name_jap,
        "other_names": media.other_names,
        "media_type": media.media_type,
        "relation_type": media.relation_type,
        "age_rating": media.age_rating,
        "description": media.description,
        "original_source": media.original_source,
        "cover_image": media.cover_image,
        "score": media.score,
        "scored_by": media.scored_by,
        "episodes": media.episodes,
        "anime_season_name": media.anime_season_name,
        "anime_season_year": media.anime_season_year,
        "airing_status": media.airing_status,
        "aired_from": media.aired_from,
        "aired_to": media.aired_to,
        "aired_to_year": media.aired_to_year,
        "duration": media.duration,
        "duration_seconds": media.duration_seconds,
        # A→Z: one media has no frequency to rank by. The same order as the ratings and
        # watchlist projections — see media_projections._name_agg.
        "genres": sorted((g.genre.name for g in media.media_genre if g.genre is not None), key=str.casefold),
        "studio": sorted((s.studio.name for s in media.media_studio if s.studio is not None), key=str.casefold),
        "anime_uuid": media.anime.uuid,
        "anime_title": media.anime.title,
        "anime_name_eng": media.anime.name_eng,
        "anime_name_jap": media.anime.name_jap,
        "anime_other_names": media.anime.other_names,
        "uuid": media.uuid,
        "total_watch_time": media.total_watch_time,
        "age_rating_numeric": media.age_rating_numeric,
    }


async def search_media_by_query(
    db: AsyncSession,
    query: str,
    filters: CatalogueSearchFilters,
    search_type: SearchType,
    user_id: int,
    *,
    sort: SortKey,
    sort_dir: SortDir | None,
    name_language: NameLanguage,
    limit: int,
    visible_media_ids: set[int] | None = None,
) -> list[MediaSearchResult]:
    logger.info(f"Query: {query}")
    logger.info(f"Filters: {filters.model_dump()}")
    logger.info(f"Search type: {search_type}")
    await ensure_fresh_for(db, user_id, sort, filters)
    states = {
        media_id: RatedState(status.value)
        for media_id, status in (await rating_dao.get_watch_status_by_media_id(db, user_id)).items()
    } if filters.rated else {}
    include, exclude = personal_scope(
        filters, states,
        await watchlist_dao.get_listed_ids(db, user_id, per_anime=False) if filters.watchlisted is not None else set(),
        include=visible_media_ids,
        scored=await own_scored_ids(db, filters, user_id, per_anime=False),
        recommended=await recommendation_dao.recommended_ids(db, user_id, per_anime=False) if filters.recommended is not None else set(),
    )
    if include is not None and not include:
        return []
    media_list: list[Media] = await media_dao.search_media_with_filters(
        db=db,
        query=query,
        filters=filters,
        search_type=search_type,
        sort=sort,
        sort_dir=sort_dir,
        name_language=name_language,
        limit=limit,
        user_id=user_id,
        include_ids=include,
        exclude_ids=exclude,
    )

    # Filled after the search, not inside it — see "Personal filters and sort" in
    # docs/features/search.md for why it stays out of `daos/search_filters`.
    # A media carries at most one of the caller's ratings, so its note is the one matched.
    ids = [m.id for m in media_list]
    rated = await rating_dao.notes_by_rated_media_id(db, user_id, ids)
    quote = bool(query) and search_type == SearchType.RATING_NOTES
    shown = await sort_values(db, sort, query, ids, user_id, per_anime=False, name_language=name_language)
    return [
        MediaSearchResult(
            **media_to_dict(m), is_rated=m.id in rated, added_at=m.created_at,
            matched_note=rated.get(m.id) if quote else None, **shown[m.id].model_dump(),
        )
        for m in media_list
    ]


def _media_to_sibling(media: Media) -> MediaSibling:
    return MediaSibling(
        uuid=media.uuid,
        title=media.title,
        name_eng=media.name_eng,
        name_jap=media.name_jap,
        cover_image=media.cover_image,
        media_type=media.media_type,
        relation_type=media.relation_type,
        episodes=media.episodes,
        airing_status=media.airing_status,
        anime_season_name=media.anime_season_name,
        anime_season_year=media.anime_season_year,
    )


async def get_media_detail(db: AsyncSession, media_uuid: UUID) -> MediaDetail:
    media = await media_dao.get_by_uuid_with_relations(db, media_uuid)
    if not media:
        raise MediaNotFoundError(str(media_uuid))

    # Chronological order via the shared helper so the carousel agrees with
    # the spoiler frontier and the anime-detail media table.
    sorted_anime_media = sorted(
        media.anime.media,
        key=lambda m: chronological_media_key(
            m.anime_season_year, m.anime_season_name, m.mal_id,
        ),
    )
    current_position = next(
        i for i, m in enumerate(sorted_anime_media) if m.id == media.id
    )
    siblings = [_media_to_sibling(m) for m in sorted_anime_media if m.id != media.id]

    score_top_percent = await media_dao.score_top_percent(db, media.id)

    return MediaDetail(
        **media_to_dict(media),
        score_top_percent=score_top_percent,
        sibling_media=siblings,
        current_position=current_position,
    )
