"""The watch-status log, written by the `watch_events_log` trigger on `ratings` for every row but
a rewatch: docs/features/ratings.md, "Watch events and rewatch". The trigger's function is
defined in its migration (`rules/database.md`).

`watched_at` is when the media reached `status`, `episodes_watched` its episodes at that status.
"""

from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKeyConstraint, Index, Integer, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel
from app.models.ratings import WatchStatus


class WatchEvent(BaseModel):
    __tablename__ = "watch_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "media_id"], ["ratings.user_id", "ratings.media_id"],
            ondelete="CASCADE", name="watch_events_rating_fkey",
        ),
    )

    user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    media_id: Mapped[int] = mapped_column(Integer, nullable=False)
    watched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    status: Mapped[WatchStatus] = mapped_column(Enum(WatchStatus), nullable=False)
    episodes_watched: Mapped[int | None] = mapped_column(Integer, nullable=True)


# Every read is one user's events, of some media or of all of them, and the trigger reads one
# media's few events in time order: (user_id, media_id) serves both, so `watched_at` needs no
# index of its own.
Index("ix_watch_events_user_media", WatchEvent.user_id, WatchEvent.media_id)
