from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_db, require_user_or_admin
from app.schemas import rating_schema
from app.services import rating_service, recommender_service
from app.services.spoiler_service import get_spoiler_visibility

router = APIRouter(prefix="/ratings", tags=["ratings"])


@router.put("/media/{media_uuid}", response_model=rating_schema.RatingOut)
async def upsert_rating(
    media_uuid: UUID,
    data: rating_schema.RatingCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_user_or_admin),
    delete_watch_history: bool = Query(default=False),
):
    """Create or update a rating for a media. Idempotent — always succeeds.
    `delete_watch_history` wipes the media's watch events alongside the write
    (used when downgrading from completed back to on_hold/dropped)."""
    return await rating_service.upsert_rating(
        db, current_user.id, media_uuid, data, delete_watch_history=delete_watch_history
    )


@router.get("/media/{media_uuid}", response_model=rating_schema.RatingOut)
async def get_rating_for_media(
    media_uuid: UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_user_or_admin),
):
    return await rating_service.get_rating_for_media(db, current_user.id, media_uuid)


@router.get("/anime/{anime_uuid}", response_model=list[rating_schema.RatingOut])
async def get_ratings_for_anime(
    anime_uuid: UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_user_or_admin),
):
    return await rating_service.get_ratings_for_anime(db, current_user.id, anime_uuid)


@router.get("", response_model=list[rating_schema.RatingOut])
async def get_user_ratings(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_user_or_admin),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return await rating_service.get_user_ratings(db, current_user.id, limit, offset)


@router.get("/scores", response_model=list[rating_schema.RatingScoreItem])
async def get_rating_score_items(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_user_or_admin),
):
    """All of the current user's ratings in a compact shape, for the
    rating-consistency helper's client-side nearest-score comparison."""
    return await rating_service.get_rating_score_items(db, current_user.id)


@router.get("/coverage", response_model=list[rating_schema.AnimeRatingCoverage])
async def get_rating_coverage(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_user_or_admin),
):
    """How completely the caller has rated each anime they have touched, and their score
    for it. Only anime with at least one rating are returned; everything else is absent
    rather than listed as untouched."""
    return await rating_service.get_rating_coverage(db, current_user.id)


@router.get("/history-start", response_model=rating_schema.HistoryStart)
async def get_history_start(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_user_or_admin),
):
    """Where the recommender reads the caller's own watching order from."""
    return await recommender_service.history_start(db, current_user.id)


@router.put("/history-start", status_code=status.HTTP_204_NO_CONTENT)
async def choose_history_start(
    data: rating_schema.HistoryStartChoice,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_user_or_admin),
):
    """Start the caller's own watching order at one of their ratings, or at the detected one. No
    body: the list and the detected start stay as the GET gave them."""
    await recommender_service.choose_history_start(db, current_user.id, data.rating)


@router.post("/{rating_uuid}/rewatch", response_model=rating_schema.RatingOut)
async def log_rewatch(
    rating_uuid: UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_user_or_admin),
):
    """Log a rewatch for a rating's media (appends a watch event, bumps watched_count)."""
    return await rating_service.log_rewatch(db, current_user.id, rating_uuid)


@router.delete("/{rating_uuid}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rating(
    rating_uuid: UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_user_or_admin),
    delete_watch_history: bool = Query(default=False),
):
    await rating_service.delete_rating(
        db, current_user.id, rating_uuid, delete_watch_history=delete_watch_history
    )


@router.put("/bulk", response_model=list[rating_schema.RatingOut])
async def bulk_upsert_ratings(
    data: rating_schema.RatingBulkCreate,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_user_or_admin),
):
    """Create or update ratings for multiple media at once."""
    return await rating_service.bulk_upsert_ratings(db, current_user.id, data)


@router.get("/spoiler-visibility", response_model=rating_schema.SpoilerVisibility)
async def spoiler_visibility(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_user_or_admin),
):
    """Compute which media UUIDs are visible (not spoiler-protected) for the current user.
    Uses the spoiler frontier algorithm based on watch progress through main media."""
    return await get_spoiler_visibility(db, current_user.id)


@router.post("/bulk-delete", status_code=status.HTTP_200_OK)
async def bulk_delete_ratings(
    data: rating_schema.RatingBulkDelete,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_user_or_admin),
    delete_watch_history: bool = Query(default=False),
):
    """Delete ratings for multiple media at once. Returns the count of deleted ratings."""
    count = await rating_service.bulk_delete_ratings(
        db, current_user.id, data.media_uuids, delete_watch_history=delete_watch_history
    )
    return {"deleted": count}
