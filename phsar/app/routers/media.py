from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user, get_db, require_user_or_admin
from app.models.users import Users
from app.schemas.anime_schema import AnimeDetail
from app.schemas.media_schema import MediaDetail
from app.schemas.recommendation_schema import AnimeRecommendation
from app.services import recommender_service
from app.services.anime_search_service import get_anime_detail
from app.services.media_search_service import get_media_detail
from app.services.user_settings_service import get_settings

router = APIRouter(prefix="/media", tags=["media"])


# Anime detail must be defined before /{media_uuid} so FastAPI matches
# the static "anime" segment instead of trying to parse it as a UUID.
@router.get("/anime/{anime_uuid}", response_model=AnimeDetail)
async def anime_detail(
    anime_uuid: UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    return await get_anime_detail(db, anime_uuid)


@router.get("/anime/{anime_uuid}/recommendation", response_model=AnimeRecommendation)
async def anime_recommendation(
    anime_uuid: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Users = Depends(require_user_or_admin),
):
    """The anime in the caller's ranking, or why it is not ranked. A guest has no ranking: 403."""
    settings = await get_settings(db, current_user.id)
    return await recommender_service.for_anime(db, current_user.id, anime_uuid, settings.name_language)


@router.get("/{media_uuid}", response_model=MediaDetail)
async def media_detail(
    media_uuid: UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    return await get_media_detail(db, media_uuid)
