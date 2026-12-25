
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import Json
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user, get_db, require_user_or_admin
from app.exceptions import InvalidRatedStateError
from app.models.media import AgeRating, MediaType, OriginalSource, RelationType
from app.models.user_settings import SpoilerLevel
from app.models.users import Users
from app.schemas.anime_schema import AnimeSearchResult
from app.schemas.media_filter_schema import (
    ANIME_RATED_STATES,
    ASCENDING_SORTS,
    MEDIA_RATED_STATES,
    UNDIRECTED_SORTS,
    AiringScope,
    CatalogueSearchFilters,
    FilterCount,
    FilterName,
    FilterPercent,
    FilterScore,
    FilterSeason,
    GenreFilter,
    MatchMode,
    MediaSearchFilters,
    RatedState,
    SearchQuery,
    SearchType,
    SortDir,
    SortKey,
)
from app.schemas.media_schema import MediaSearchResult
from app.schemas.search_schema import SearchResultDB
from app.services.anime_search_service import (
    anime_ranks,
    matching_anime_uuids,
    search_anime_by_query,
)
from app.services.media_search_service import search_media_by_query
from app.services.search_service import handle_search_mal_api_results
from app.services.spoiler_service import get_visible_media_ids
from app.services.user_settings_service import get_settings

router = APIRouter(prefix="/search", tags=["search"])

# The most one search returns.
MAX_SEARCH_LIMIT = 1000
SearchLimit = Annotated[int, Query(ge=1, le=MAX_SEARCH_LIMIT, description="How many results to return.")]


def _named(keys: frozenset[SortKey]) -> str:
    """`keys` for the description, read off the sets the ordering uses so it can't drift from them."""
    names = [f"`{key.value}`" for key in SortKey if key in keys]
    return " and ".join(filter(None, [", ".join(names[:-1]), names[-1]]))


SortDirParam = Annotated[SortDir | None, Query(
    description=f"Direction; by default {_named(ASCENDING_SORTS)} ascend and the rest "
    f"descend. Ignored with {_named(UNDIRECTED_SORTS)}, which each order one way only.",
)]


def _check_rated_grain(filters: CatalogueSearchFilters, allowed: frozenset[RatedState]) -> None:
    if filters.rated and (foreign := [s.value for s in filters.rated if s not in allowed]):
        raise InvalidRatedStateError(foreign)


async def get_sort(
    sort: SortKey = Query(
        default=SortKey.RELEVANCE,
        description="Result order. `relevance` is the query's own match order, and `top_rated` "
        "without a query. Any other sort orders the same matching rows. `your_rating` is your "
        "rating of a media, or the mean over an anime's rated media; unrated last. `for_you` is your "
        "recommendations' order, a media at its anime's place and in watching order within it; "
        "unranked last. `release` is the "
        "next announced season, else the latest aired; `aired` the later of the day the main story last "
        "finished and an airing main season's finale, else today while it airs, else its closest announced "
        "season's first day, else TBA after every date — a media at its own. `announced` is when the newest announced "
        "main-story entry was added; nothing announced last.",
    ),
    current_user: Users = Depends(get_current_user),
) -> SortKey:
    # A sort by your own data gates like the endpoints that read it (rules/backend.md, Roles).
    if sort in (SortKey.YOUR_RATING, SortKey.FOR_YOU):
        await require_user_or_admin(current_user)
    return sort


async def get_search_type(
    search_type: SearchType = Query(
        default=SearchType.TITLE,
        description="What the query matches.",
    ),
    current_user: Users = Depends(get_current_user),
) -> SearchType:
    # Gated on the mode, not the query, as `watchlisted=false` is on the filter alone.
    if search_type == SearchType.RATING_NOTES:
        await require_user_or_admin(current_user)
    return search_type


def get_media_filters(
    relation_type: list[RelationType] | None = Query(default=None),
    media_type: list[MediaType] | None = Query(default=None),
    age_rating: list[AgeRating] | None = Query(default=None),
    airing_status: list[FilterName] | None = Query(default=None),
    anime_season: list[FilterSeason] | None = Query(default=None),
    studio_name: list[FilterName] | None = Query(default=None),
    original_source: list[OriginalSource] | None = Query(default=None),
    score_min: FilterScore | None = None,
    score_max: FilterScore | None = None,
    scored_by_min: FilterCount | None = None,
    scored_by_max: FilterCount | None = None,
    episodes_min: FilterCount | None = None,
    episodes_max: FilterCount | None = None,
    duration_per_episode_min: FilterCount | None = None,
    duration_per_episode_max: FilterCount | None = None,
    total_watch_time_min: FilterCount | None = None,
    total_watch_time_max: FilterCount | None = None,
    top_percent: FilterPercent | None = Query(
        default=None,
        description="Keep the rows whose \"Top N%\" badge reads this percentage or better.",
    ),
    # `Json()` as outer `Annotated` metadata: FastAPI rejects `Json[X] | None` at import.
    genres: Annotated[GenreFilter | None, Json(), Query(
        description="Genre groups as JSON, `{mode, groups: [{mode, include, exclude_mode, exclude}]}`: "
        "a group needs any or all of `include`, and not any or not all of `exclude`; `mode` joins the "
        "groups. An anime carries a genre when most of its media do.",
    )] = None,
    studio_mode: MatchMode = Query(
        default=MatchMode.ANY, description="Whether a row needs one of the selected studios or every one.",
    ),
    airing_scope: AiringScope = Query(
        default=AiringScope.ALL,
        description="Which media an anime's `airing_status` is read from: all, as its card shows, or "
        "the main story's alone. The media grain ignores it.",
    ),
) -> MediaSearchFilters:
    return MediaSearchFilters(
        relation_type=relation_type,
        media_type=media_type,
        age_rating=age_rating,
        airing_status=airing_status,
        anime_season=anime_season,
        studio_name=studio_name,
        original_source=original_source,
        score_min=score_min,
        score_max=score_max,
        scored_by_min=scored_by_min,
        scored_by_max=scored_by_max,
        episodes_min=episodes_min,
        episodes_max=episodes_max,
        duration_per_episode_min=duration_per_episode_min,
        duration_per_episode_max=duration_per_episode_max,
        total_watch_time_min=total_watch_time_min,
        total_watch_time_max=total_watch_time_max,
        top_percent=top_percent,
        genres=genres,
        studio_mode=studio_mode,
        airing_scope=airing_scope,
    )


async def get_catalogue_filters(
    media_filters: MediaSearchFilters = Depends(get_media_filters),
    with_sequels: bool | None = Query(
        default=None,
        description="Keep the anime with more than one main-story entry, or those with at most one; "
        "a media is kept by its anime's.",
    ),
    rated: list[RatedState] | None = Query(
        default=None,
        description="Keep the rows in any of these states of your ratings. Anime: `none`, "
        "`in_progress`, `on_hold`, `dropped`, `main`, `all`. Media: `none`, or your rating's watch status.",
    ),
    watchlisted: bool | None = Query(
        default=None, description="Keep the rows on your watchlist, or the rows off it; an anime is on it "
        "when any of its media is.",
    ),
    recommended: bool | None = Query(
        default=None, description="Keep the rows your recommendations hold, or the rows they don't; a "
        "media is held when its anime is.",
    ),
    your_score_min: FilterScore | None = Query(
        default=None, description="Keep the rows you scored this or higher: a media's own rating, an "
        "anime's mean over its rated media. Unrated rows never pass.",
    ),
    your_score_max: FilterScore | None = None,
    your_top_percent: FilterPercent | None = Query(
        default=None,
        description="Keep the rows in this top percentage of your own scores, ranked as the \"Top N%\" badge.",
    ),
    current_user: Users = Depends(get_current_user),
) -> CatalogueSearchFilters:
    filters = CatalogueSearchFilters(
        **media_filters.model_dump(), with_sequels=with_sequels, rated=rated, watchlisted=watchlisted,
        recommended=recommended,
        your_score_min=your_score_min, your_score_max=your_score_max, your_top_percent=your_top_percent,
    )
    if filters.rated or filters.watchlisted is not None or filters.recommended is not None or filters.own_score_set:
        await require_user_or_admin(current_user)
    return filters


@router.get("/anime", response_model=list[AnimeSearchResult])
async def search_anime(
    query: Annotated[SearchQuery, Query(description="Search query string.")] = "",
    search_type: SearchType = Depends(get_search_type),
    sort: SortKey = Depends(get_sort),
    sort_dir: SortDirParam = None,
    limit: SearchLimit = 50,
    filters: CatalogueSearchFilters = Depends(get_catalogue_filters),
    current_user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _check_rated_grain(filters, ANIME_RATED_STATES)

    settings = await get_settings(db, current_user.id)
    return await search_anime_by_query(
        db=db,
        query=query,
        filters=filters,
        search_type=search_type,
        sort=sort,
        sort_dir=sort_dir,
        name_language=settings.name_language,
        limit=limit,
        user_id=current_user.id,
    )


@router.get("/anime/uuids", response_model=list[UUID])
async def search_anime_uuids(
    filters: CatalogueSearchFilters = Depends(get_catalogue_filters),
    current_user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Every anime the filters keep, unordered and uncapped: the galaxy map lights them.
    No query: a description match is a ranked list cut at a margin, which a set of lit
    stars cannot show."""
    _check_rated_grain(filters, ANIME_RATED_STATES)
    return await matching_anime_uuids(db, filters, current_user.id)


@router.get("/anime/ranks", response_model=dict[UUID, int])
async def search_anime_ranks(
    sort: SortKey = Depends(get_sort),
    filters: CatalogueSearchFilters = Depends(get_catalogue_filters),
    current_user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The galaxy map's rankings (`AnimeDAO.anime_ranks`), uncapped and with no query, as
    `/anime/uuids`."""
    _check_rated_grain(filters, ANIME_RATED_STATES)
    return await anime_ranks(db, filters, current_user.id, sort=sort)


@router.get("/mal", response_model=list[SearchResultDB])
async def search_mal(
    query: SearchQuery,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_user_or_admin),
):
    # The route returns the legacy result-list shape unchanged; the new
    # attach_actions field is dispatcher-only (system jobs decide whether
    # to auto-attach; the public search route never does).
    result = await handle_search_mal_api_results(query=query, db=db)
    return result.search_result_db_list


@router.get("/media", response_model=list[MediaSearchResult])
async def search_media(
    query: Annotated[SearchQuery, Query(description="The search query string (e.g., anime title).")] = "",
    search_type: SearchType = Depends(get_search_type),
    sort: SortKey = Depends(get_sort),
    sort_dir: SortDirParam = None,
    limit: SearchLimit = 50,
    filters: CatalogueSearchFilters = Depends(get_catalogue_filters),
    current_user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _check_rated_grain(filters, MEDIA_RATED_STATES)

    # Hide mode: only show media within the spoiler frontier
    visible_media_ids = None
    settings = await get_settings(db, current_user.id)
    if settings.spoiler_level == SpoilerLevel.hide:
        visible_media_ids = await get_visible_media_ids(db, current_user.id)

    return await search_media_by_query(
        db=db,
        query=query,
        filters=filters,
        search_type=search_type,
        user_id=current_user.id,
        sort=sort,
        sort_dir=sort_dir,
        name_language=settings.name_language,
        limit=limit,
        visible_media_ids=visible_media_ids,
    )
