from fastapi import APIRouter, Depends, Query
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user, get_db, verify_url_token
from app.exceptions import MalformedTokenError
from app.schemas.auth_schema import TokenPayload
from app.schemas.genre_schema import GenreOut
from app.schemas.media_filter_schema import (
    ExtendedMediaSearchFilters,
    MediaFilterValues,
    ViewType,
)
from app.services.filter_service import fetch_filter_values, fetch_genres
from app.services.token_service import generate_search_token

router = APIRouter(prefix="/filters", tags=["filters"])

@router.get("/options", response_model=MediaFilterValues)
async def get_filter_values(
    view_type: ViewType = Query(default=ViewType.ANIME),
    current_user = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await fetch_filter_values(db, view_type=view_type)

@router.get("/genres", response_model=list[GenreOut])
async def get_genres(
    current_user = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Genre names + descriptions for the frontend's genre-badge tooltips."""
    return await fetch_genres(db)

@router.post("/create-token", response_model=TokenPayload)
async def create_search_token(
    filters: ExtendedMediaSearchFilters,
    current_user = Depends(get_current_user),
):
    return generate_search_token(filters)

# A GET: it only decodes, so the frontend's default read timeout covers it.
@router.get("/verify-token", response_model=ExtendedMediaSearchFilters)
async def verify_search_token(
    token: str,
    current_user = Depends(get_current_user),
):
    decoded = verify_url_token(token)
    decoded.pop("ver", None)
    # A link minted before a filter's validation tightened passes the version check
    # but no longer validates. Bumping the version would expire every link to catch
    # those few, so they fail here as a bad token instead.
    try:
        return ExtendedMediaSearchFilters(**decoded)
    except ValidationError:
        raise MalformedTokenError() from None
