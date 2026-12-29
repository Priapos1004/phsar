
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user, get_db, require_user_or_admin
from app.exceptions import InvalidRatedStateError
from app.models.user_settings import SpoilerLevel
from app.models.users import Users
from app.schemas.anime_schema import AnimeSearchResult
from app.schemas.media_filter_schema import (
    ANIME_RATED_STATES,
    ASCENDING_SORTS,
    MEDIA_RATED_STATES,
    UNDIRECTED_SORTS,
    CatalogueSearchFilters,
    RatedState,
    SearchQuery,
    SearchType,
    SortDir,
    SortKey,
)
from app.schemas.media_schema import MediaSearchResult
from app.services.anime_search_service import (
    anime_ranks,
    matching_anime_uuids,
    search_anime_by_query,
)
from app.services.media_search_service import search_media_by_query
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
        "season's first day, else TBA after every date — a media at its own; a year alone stands for its last "
        "day, a finish never past today. `announced` is when the newest announced "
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


async def get_catalogue_filters(
    filters: Annotated[CatalogueSearchFilters, Query()],
    current_user: Users = Depends(get_current_user),
) -> CatalogueSearchFilters:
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
