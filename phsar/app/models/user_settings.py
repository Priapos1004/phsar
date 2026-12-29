import enum
from typing import TYPE_CHECKING

from sqlalchemy import Enum, ForeignKey, Integer, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel

if TYPE_CHECKING:
    from app.models.users import Users


class NameLanguage(str, enum.Enum):
    english = "english"
    japanese = "japanese"
    romaji = "romaji"


class DefaultSearchView(str, enum.Enum):
    anime = "anime"
    media = "media"


class RatingStep(str, enum.Enum):
    half = "0.5"
    quarter = "0.25"
    tenth = "0.1"
    hundredth = "0.01"


class SpoilerLevel(str, enum.Enum):
    off = "off"
    blur = "blur"
    hide = "hide"


class HotSetting(str, enum.Enum):
    """The hot level: docs/features/recommender.md, "The hot tier"."""
    all = "all"
    airing = "airing"
    finale_7_days = "finale_7_days"
    finale_3_days = "finale_3_days"
    finale_1_day = "finale_1_day"
    none = "none"


class Theme(str, enum.Enum):
    default = "default"
    red = "red"
    blue = "blue"
    green = "green"


class UserSettings(BaseModel):
    """A user's settings. `user_settings_events_log` logs every column as a setting
    (`models/user_settings_event.py`): one that is not a setting joins the function's exclusions in
    a new migration that replaces it."""

    __tablename__ = "user_settings"

    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)

    theme: Mapped[Theme] = mapped_column(Enum(Theme), nullable=False, default=Theme.default)
    name_language: Mapped[NameLanguage] = mapped_column(Enum(NameLanguage), nullable=False, default=NameLanguage.english)
    default_search_view: Mapped[DefaultSearchView] = mapped_column(Enum(DefaultSearchView), nullable=False, default=DefaultSearchView.anime)
    rating_step: Mapped[RatingStep] = mapped_column(Enum(RatingStep), nullable=False, default=RatingStep.half)
    spoiler_level: Mapped[SpoilerLevel] = mapped_column(Enum(SpoilerLevel), nullable=False, default=SpoilerLevel.off)
    # The recommender's: the rating the user's own watching order starts at (None detects it),
    # and how much of what reads hot may be recommended (docs/features/recommender.md).
    history_start_rating_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("ratings.id", ondelete="SET NULL"), nullable=True,
    )
    recommend_hot: Mapped[HotSetting] = mapped_column(
        Enum(HotSetting), nullable=False, default=HotSetting.all, server_default=text("'all'"),
    )

    # Relationships
    users: Mapped["Users"] = relationship("Users", back_populates="settings", lazy="raise")
