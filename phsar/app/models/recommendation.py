"""A user's stored recommendation ranking, the key it was computed for, and the stretches
each pick spent in the row — docs/features/recommender.md."""

import enum
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.base import BaseModel, enum_values


class RecommendationConcept(str, enum.Enum):
    """A reason the ranking gives (`recommender_compute.CONCEPTS`): a tile's heading, and what
    each stretch of the exposure log is filed under."""
    WATCHLIST = "watchlist"
    CONTINUATION = "continuation"
    FINALE = "finale"
    RELEASE = "release"
    GENRE = "genre"
    GALAXY = "galaxy"
    LENGTH = "length"
    MAL = "mal"
    PREDICTED_SCORE = "predicted_score"
    FAVOURITE = "favourite"
    HIDDEN_GEM = "hidden_gem"
    NEXT_PART = "next_part"


class RecommendationVerdict(str, enum.Enum):
    """`recommender_compute.Tile.verdict`."""
    RECOMMENDED = "recommended"
    RANKED = "ranked"
    NOT_RECOMMENDED = "not_recommended"


class HotReason(str, enum.Enum):
    """Why an anime reads hot (`recommender_compute.HOT_REASONS`): a season airing, or one due next
    season or earlier."""
    AIRING = "airing"
    SOON = "soon"


_CONCEPT = Enum(RecommendationConcept, name="recommendation_concept", values_callable=enum_values)
# Why an anime reads hot, as a list wherever it is stored, so a new reason extends the type rather
# than the rows' shape.
_HOT = ARRAY(Enum(HotReason, name="hot_reason", values_callable=enum_values))


class Recommendation(Base):
    """One anime in a user's ranking. On bare `Base` like `user_visible_media`: a cache
    deleted and rewritten whole on every recompute, so a uuid would name nothing for longer
    than one ranking and its timestamps would repeat the state row's. A pick as it was shown
    lives on in `RecommendationExposure`."""

    __tablename__ = "recommendations"

    # No index=True: the PK's own btree covers it (see BaseModel.id).
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    anime_id: Mapped[int] = mapped_column(Integer, ForeignKey("anime.id", ondelete="CASCADE"), nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    verdict: Mapped[RecommendationVerdict] = mapped_column(
        Enum(RecommendationVerdict, name="recommendation_verdict", values_callable=enum_values), nullable=False,
    )
    held: Mapped[bool] = mapped_column(Boolean, nullable=False)  # `Tile.held`: in the hot tier
    hot: Mapped[list[HotReason]] = mapped_column(_HOT, nullable=False, server_default=text("'{}'"))  # `Tile.hot`
    heading: Mapped[RecommendationConcept | None] = mapped_column(_CONCEPT, nullable=True)
    # `Tile.lines` as `RecommendationDAO._stored` writes them; `reasons` reads their ids into names.
    lines: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)

    __table_args__ = (UniqueConstraint("user_id", "anime_id", name="uq_recommendations_user_anime"),)


class RecommendationState(BaseModel):
    """The inputs a user's stored ranking was computed from, and whether its Home row has been
    logged as seen. Sidecar to `users`."""

    __tablename__ = "recommendation_state"

    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False,
    )
    inputs_key: Mapped[str] = mapped_column(String, nullable=False)
    exposed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class RecommendationResume(BaseModel):
    """The past a user's last ranking kept (`recommender_compute.Resume`). Sidecar to `users`,
    derived whole from the rest."""

    __tablename__ = "recommendation_resume"

    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False,
    )
    state: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)  # `Resume.to_bytes`


class RecommendationExposure(BaseModel):
    """One stretch an anime spent in a user's row: opened at `created_at`, last seen there at
    `last_seen_at`, filed under the heading it opened with, and `open` while the anime is in the
    row last logged. Its own columns rather than `modified_at`, which any update moves."""

    __tablename__ = "recommendation_exposure"

    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    anime_id: Mapped[int] = mapped_column(Integer, ForeignKey("anime.id", ondelete="CASCADE"), nullable=False)
    best_rank: Mapped[int] = mapped_column(Integer, nullable=False)  # its best position in the row
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    open: Mapped[bool] = mapped_column(Boolean, nullable=False)
    concept: Mapped[RecommendationConcept | None] = mapped_column(_CONCEPT, nullable=True)


Index("ix_recommendation_exposure_user_anime", RecommendationExposure.user_id, RecommendationExposure.anime_id)
# One open stretch per anime: a second would split its time in the row in two.
Index(
    "uq_recommendation_exposure_open", RecommendationExposure.user_id, RecommendationExposure.anime_id,
    unique=True, postgresql_where=text("open"),
)


class RecommendationHot(BaseModel):
    """One stretch an anime read hot in a user's stored rankings, whatever their hot setting, for
    the same reasons and finale: opened at `created_at`, closed at `closed_at` by the first ranking
    that read it otherwise, NULL while open."""

    __tablename__ = "recommendation_hot"

    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    anime_id: Mapped[int] = mapped_column(Integer, ForeignKey("anime.id", ondelete="CASCADE"), nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reasons: Mapped[list[HotReason]] = mapped_column(_HOT, nullable=False, server_default=text("'{}'"))
    # Its airing blockers' latest finale; NULL when one is undated or none airs (then it is `soon`).
    finale: Mapped[date | None] = mapped_column(Date, nullable=True)


Index("ix_recommendation_hot_user_anime", RecommendationHot.user_id, RecommendationHot.anime_id)
# One open stretch per anime, as the exposure log keeps.
Index(
    "uq_recommendation_hot_open", RecommendationHot.user_id, RecommendationHot.anime_id,
    unique=True, postgresql_where=text("closed_at IS NULL"),
)
