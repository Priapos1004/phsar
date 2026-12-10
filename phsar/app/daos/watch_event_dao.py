from sqlalchemy import Row, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.daos.base_dao import BaseDAO
from app.models.ratings import WatchStatus
from app.models.watch_event import WatchEvent


class WatchEventDAO(BaseDAO[WatchEvent]):
    """Reads the watch-status log and appends a rewatch, the one row the trigger can't write
    (docs/features/ratings.md, "Watch events and rewatch")."""

    def __init__(self):
        super().__init__(WatchEvent)

    async def append_rewatch(self, db: AsyncSession, user_id: int, media_id: int, episodes_watched: int | None) -> WatchEvent:
        """Another completion of a completed media, dated now (`server_default`)."""
        return await self.create(db, WatchEvent(
            user_id=user_id, media_id=media_id, status=WatchStatus.completed, episodes_watched=episodes_watched,
        ))

    async def log(self, db: AsyncSession, user_id: int) -> list[Row]:
        """The user's whole log, `(media_id, watched_at, status, episodes_watched)` in time order."""
        stmt = (
            select(WatchEvent.media_id, WatchEvent.watched_at, WatchEvent.status, WatchEvent.episodes_watched)
            .where(WatchEvent.user_id == user_id).order_by(WatchEvent.watched_at, WatchEvent.id)
        )
        return list((await db.execute(stmt)).all())

    async def counts_for_user_media_ids(
        self, db: AsyncSession, user_id: int, media_ids: list[int]
    ) -> dict[int, int]:
        """Batch watched_count (= number of completions) per media for one user. Media never
        completed are absent from the map; callers default those to 0. Single grouped query —
        avoids N+1 when shaping a list of ratings."""
        if not media_ids:
            return {}
        stmt = (
            select(WatchEvent.media_id, func.count())
            .where(
                WatchEvent.user_id == user_id, WatchEvent.media_id.in_(media_ids),
                WatchEvent.status == WatchStatus.completed,
            )
            .group_by(WatchEvent.media_id)
        )
        result = await db.execute(stmt)
        return dict(result.tuples().all())
