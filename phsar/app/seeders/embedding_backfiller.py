import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.daos.user_dao import UserDAO
from app.exceptions import CouldNotValidateCredentialsError
from app.models.anime import Anime
from app.models.anime_search import AnimeSearch
from app.models.media import Media
from app.models.media_search import MediaSearch
from app.models.rating_search import RatingSearch
from app.models.ratings import Ratings
from app.services import galaxy_service
from app.services.anime_search_service import anime_title_texts
from app.services.media_search_service import media_title_texts
from app.services.vector_embedding_service import (
    cosine_similarity,
    create_anime_embedding,
    create_media_embedding,
    create_rating_embedding,
    encode_description,
    regenerate_anime_embedding,
    regenerate_media_embedding,
    regenerate_rating_embedding,
)

logger = logging.getLogger(__name__)

user_dao = UserDAO()

# Default rows per commit in a pass of the full re-embed (`reembed_all_embeddings`), and rows
# per log line. Small batches bound the transaction and the lost-work window without paying
# a commit per row.
_REEMBED_COMMIT_BATCH = 50

# Two encodes of one text are the same vector from this cosine up: the gap to 1 only absorbs
# the float noise between them.
SAME_VECTOR = 0.9999


async def _backfill_anime_embeddings(db: AsyncSession):
    stmt = (
        select(Anime)
        .outerjoin(AnimeSearch, AnimeSearch.anime_id == Anime.id)
        .where(AnimeSearch.id.is_(None))
    )
    result = await db.execute(stmt)
    missing = result.scalars().all()

    count = 0
    for anime in missing:
        try:
            await create_anime_embedding(
                db,
                anime_id=anime.id,
                title_texts=anime_title_texts(anime),
                description_text=anime.description or "",
            )
            count += 1
            logger.info(f"Backfilled embedding for Anime: {anime.title} (ID: {anime.id})")
        except Exception:
            logger.exception(f"Failed to backfill embedding for Anime: {anime.title} (ID: {anime.id})")

    return count


async def _backfill_media_embeddings(db: AsyncSession):
    stmt = (
        select(Media)
        .outerjoin(MediaSearch, MediaSearch.media_id == Media.id)
        .where(MediaSearch.id.is_(None))
    )
    result = await db.execute(stmt)
    missing = result.scalars().all()

    count = 0
    for media in missing:
        try:
            await create_media_embedding(
                db,
                media_id=media.id,
                title_texts=media_title_texts(media),
                description_text=media.description or "",
            )
            count += 1
            logger.info(f"Backfilled embedding for Media: {media.title} (ID: {media.id})")
        except Exception:
            logger.exception(f"Failed to backfill embedding for Media: {media.title} (ID: {media.id})")

    return count


async def _backfill_rating_embeddings(db: AsyncSession):
    stmt = (
        select(Ratings)
        .outerjoin(RatingSearch, RatingSearch.rating_id == Ratings.id)
        .where(Ratings.note.isnot(None), RatingSearch.id.is_(None))
    )
    result = await db.execute(stmt)
    missing = result.scalars().all()

    count = 0
    for rating in missing:
        try:
            assert rating.note is not None  # the query selects noted ratings only
            await create_rating_embedding(db, rating_id=rating.id, note=rating.note)
            count += 1
            logger.info(f"Backfilled embedding for Rating ID: {rating.id}")
        except Exception:
            logger.exception(f"Failed to backfill embedding for Rating ID: {rating.id}")

    return count


async def backfill_embeddings(db: AsyncSession):
    """Backfill missing embeddings for anime, media, and ratings.

    Runs at startup so any row without one gets one. A model change goes through
    `reembed_all_embeddings` instead.
    """
    anime_count = await _backfill_anime_embeddings(db)
    media_count = await _backfill_media_embeddings(db)
    rating_count = await _backfill_rating_embeddings(db)

    total = anime_count + media_count + rating_count
    if total:
        logger.info(
            f"Backfilled embeddings: {anime_count} anime, {media_count} media, {rating_count} ratings"
        )
        await db.commit()


async def _reembed(
    db: AsyncSession, label: str, model, ids_stmt, regenerate, commit_every: int = _REEMBED_COMMIT_BATCH,
) -> int:
    """Each row re-read at its turn in its own savepoint: a live write's clash skips it, any
    other failure (the model, the database) ends the pass."""
    ids = (await db.execute(ids_stmt)).scalars().all()
    for i, row_id in enumerate(ids, start=1):
        try:
            async with db.begin_nested():
                row = await db.get(model, row_id, populate_existing=True)
                if row is not None:
                    await regenerate(row)
        except IntegrityError:
            logger.warning(f"Re-embed {label}: skipped row {i}, changed under the pass", exc_info=True)
        if i % commit_every == 0:
            await db.commit()
        if i % _REEMBED_COMMIT_BATCH == 0:
            logger.info(f"Re-embed {label}: {i}/{len(ids)}")
    await db.commit()
    return len(ids)


async def _reembed_note(db: AsyncSession, rating: Ratings) -> None:
    """The note is read again under the lock its user's saves take: a save landing after the row
    was loaded would otherwise have its vector replaced by the old note's. A note cleared since
    comes back empty, and stays without a vector."""
    try:
        await user_dao.lock(db, rating.user_id)
    except CouldNotValidateCredentialsError:
        return  # the rating went with its user's account
    note = await db.scalar(select(Ratings.note).where(Ratings.id == rating.id))
    await regenerate_rating_embedding(db, rating_id=rating.id, note=note)


async def embeddings_are_stale(db: AsyncSession) -> bool:
    """Whether the stored vectors predate what `generate_embedding` produces now.
    Re-encodes one stored row, the lowest-id anime, and
    compares: one encode per check instead of a flag someone must remember to
    flip, where forgetting leaves search comparing two models without an error.

    `reembed_all_embeddings` writes that row last, so it reads stale for the whole pass: a
    pass cut short leaves it stale for the next boot to retry, and
    `galaxy_rebuild_dispatcher` refuses while it does.

    It sees only a change that moves this row. One that moves others alone (a shorter encode
    length cuts only long texts) passes unseen, at a boot and after a restore alike.

    It assumes the pass is that row's only writer under a new encoder. Anything else that
    re-encodes the row breaks that, rarely and silently: a pre-yield backfill, or a live write
    landing before this check, skips the re-embed outright; one landing mid-pass lets an
    interrupted pass read as done."""
    row = (await db.execute(
        select(Anime, AnimeSearch.description_embedding)
        .join(AnimeSearch, AnimeSearch.anime_id == Anime.id)
        .order_by(Anime.id)
        .limit(1)
    )).first()
    if row is None:
        return False
    anime, stored = row
    fresh = await encode_description(anime_title_texts(anime), anime.description or "")
    return cosine_similarity(stored, fresh) < SAME_VECTOR


async def reembed_all_embeddings(db: AsyncSession) -> dict[str, int]:
    """Regenerate EVERY search embedding in place via the current
    `generate_embedding`.

    Distinct from `backfill_embeddings`, which only fills NULL rows: this
    overwrites existing vectors, after any change to what a stored vector is built
    from — query and stored vectors must come from the same model and text.

    In-place regen (delete+insert per row) keeps search serving the old
    vectors until each row is overwritten — no empty-result window. After a
    model change those old vectors sit in the other model's space, so semantic
    results are poor until the pass ends; that window is accepted.
    Re-running is idempotent (re-encoding a row with the current model yields the
    same vector, to float noise)."""
    logger.info("Stored embeddings are stale — re-embedding entire catalog")
    # Anime last, highest id first: the probe's row is the last one written
    # (`embeddings_are_stale`).
    counts = {
        "media": await _reembed(db, "media", Media, select(Media.id), lambda media: regenerate_media_embedding(
            db, media_id=media.id, title_texts=media_title_texts(media),
            description_text=media.description or "",
        )),
        "ratings": await _reembed(
            db, "ratings", Ratings, select(Ratings.id).where(Ratings.note.isnot(None)),
            lambda rating: _reembed_note(db, rating),
            commit_every=1,  # each holds its user's lock until the commit
        ),
        "anime": await _reembed(
            db, "anime", Anime, select(Anime.id).order_by(Anime.id.desc()),
            lambda anime: regenerate_anime_embedding(
                db, anime_id=anime.id, title_texts=anime_title_texts(anime),
                description_text=anime.description or "",
            ),
        ),
    }
    logger.info(
        f"Re-embed complete: {counts['anime']} anime, {counts['media']} media, {counts['ratings']} ratings"
    )
    return counts


async def sync_vectors_and_map(db: AsyncSession) -> None:
    """Re-embed when the stored vectors are stale, then bring the galaxy map in line with
    them. The map's check waits for the re-embed and is skipped when it fails, so a fit it
    asks for never reads half-re-encoded vectors."""
    if await embeddings_are_stale(db):
        await reembed_all_embeddings(db)
        await galaxy_service.vectors_reembedded(db)
    await galaxy_service.ensure_map(db, now=datetime.now(UTC))
    await galaxy_service.place_unplaced(db)
