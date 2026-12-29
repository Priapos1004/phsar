import enum
from datetime import date
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    Date,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    SQLColumnExpression,
    String,
    case,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, enum_values

if TYPE_CHECKING:
    from app.models.anime import Anime
    from app.models.media_freshness import MediaFreshness
    from app.models.media_genre import MediaGenre
    from app.models.media_relation_edges import MediaRelationEdges
    from app.models.media_search import MediaSearch
    from app.models.media_studio import MediaStudio
    from app.models.ratings import Ratings
    from app.models.watchlist import Watchlist


class MediaType(str, enum.Enum):
    TV = "TV"
    TVSpecial = "TVSpecial"
    Movie = "Movie"
    OVA = "OVA"
    ONA = "ONA"
    Special = "Special"

class RelationType(str, enum.Enum):
    Main = "main"
    Summary = "summary"
    SideStory = "side_story"
    AlternativeVersion = "alternative_version"


# The story-advancing set. `main` is the canonical backbone; `alternative_version`
# covers retellings that extend or diverge from it (Evangelion Rebuild, Hokuto no Ken
# alts). Every question that turns on "does this advance the story" reads this set.
#
# A frozenset of enum MEMBERS, which `in` and `.in_()` both take — and because
# RelationType is a str-enum hashing by value, a plain `"main"` from a flat projection
# matches too, so no caller needs a `.value` conversion.
MAIN_STORY_RELATIONS = frozenset({RelationType.Main, RelationType.AlternativeVersion})

# Per-relation-type weights for the anime-level MAL "quality score" (the displayed
# avg score/votes AND the "Top N%" pill/search ranking, which share these inputs).
# An anime's score reflects its MAIN STORY (`MAIN_STORY_RELATIONS`); side stories and
# recaps are excluded (weight 0).
#
# Deliberately spelled out rather than derived from that set: this is the scoring dial
# alone, and a weight given to side stories here must not also change what
# `MAIN_STORY_RELATIONS` admits. Same answer today, different questions.
#
# This map is the SINGLE source of truth: the SQL twin (weighted_mean_*_expr in
# daos/search_filters.py) and the Python twin (anime_search_service
# ._compute_anime_aggregates) both read it, so changing a weight is the whole knob
# — giving side stories a small weight is a one-line edit.
#
# Why {1,1,0,0} deliberately (prod-data study + rejected alternatives): see
# compound-docs/2026-07-19-*.md.
RELATION_SCORE_WEIGHTS = {
    RelationType.Main: 1.0,
    RelationType.AlternativeVersion: 1.0,
    RelationType.SideStory: 0.0,
    RelationType.Summary: 0.0,
}

class SeasonType(str, enum.Enum):
    Winter = "Winter"
    Spring = "Spring"
    Summer = "Summer"
    Fall   = "Fall"


# MAL's `source` vocabulary. The values are the display labels, in the Title Case
# the other badges use, so the frontend renders them as they arrive. Adding one is a
# member here, an entry in `mal_scraper._SOURCE_MAP`, and a migration
# (rules/database.md).
class OriginalSource(str, enum.Enum):
    Original = "Original"
    Manga = "Manga"
    FourKomaManga = "4-Koma Manga"
    WebManga = "Web Manga"
    DigitalManga = "Digital Manga"
    Novel = "Novel"
    LightNovel = "Light Novel"
    WebNovel = "Web Novel"
    VisualNovel = "Visual Novel"
    Game = "Game"
    CardGame = "Card Game"
    Book = "Book"
    PictureBook = "Picture Book"
    Radio = "Radio"
    Music = "Music"
    MixedMedia = "Mixed Media"
    Other = "Other"


# Chronological rank of a season within its year. Lives beside the enum rather than in
# one of its consumers because both layers need it: services sort by it in Python,
# `search_filters.SEASON_KEY` builds a SQL CASE from it. Keyed by members, but the
# str-enum hashes by value, so a caller holding a plain `"Fall"` looks up just as well.
#
# Distinct from `mal_scraper._SEASON_ORDER`, the lowercase MAL/URL vocabulary; this is
# the catalog's title-cased one. `SEASONS_IN_ORDER` is the same order as a sequence, for
# stepping from one season to the next.
SEASONS_IN_ORDER = (SeasonType.Winter, SeasonType.Spring, SeasonType.Summer, SeasonType.Fall)
SEASON_ORDER: dict[str, int] = {season: rank for rank, season in enumerate(SEASONS_IN_ORDER, start=1)}
# Where a media sits in a year MAL names no season for: after every season it could still get.
YEAR_ONLY_RANK = len(SEASON_ORDER) + 1

# The sentinel `media.airing_status` values MAL returns. Here, beside the column
# that stores them, for the same reason as SEASON_ORDER above: both layers read
# them, and four DAOs filtering on `airing_status` should not have to import up
# into `services/` to name their own column's values. `relation_classifier` still
# owns what they *mean* — the substance gate reads them via _METADATA_PENDING_STATUSES.
AIRING_STATUS_CURRENTLY_AIRING = "Currently Airing"
AIRING_STATUS_FINISHED_AIRING = "Finished Airing"
AIRING_STATUS_NOT_YET_AIRED = "Not yet aired"

# MAL's rating vocabulary, as its own descriptive labels. Adding one is a member here,
# its tier in AGE_RATING_TIERS, an entry in `mal_scraper._AGE_RATING_MAP`, and a
# migration (rules/database.md) — plus a label in the frontend's `AGE_RATING_LABELS`
# when its tier is new.
class AgeRating(str, enum.Enum):
    G = "G - All Ages"
    PG = "PG - Children"
    PG13 = "PG-13 - Teens 13 or older"
    R = "R - 17+ (violence & profanity)"
    RPlus = "R+ - Mild Nudity"
    # Never stored — the hentai skip runs before every write — but a member, so
    # `mal_scraper.is_hentai` compares the translated value like any other.
    Rx = "Rx - Hentai"


# The minimum age each rating stands for — what `age_rating_numeric` reads.
AGE_RATING_TIERS: dict[AgeRating, int] = {
    AgeRating.G: 0,
    AgeRating.PG: 6,
    AgeRating.PG13: 13,
    AgeRating.R: 17,
    AgeRating.RPlus: 18,
    AgeRating.Rx: 18,
}

class Media(BaseModel):
    __tablename__ = "media"

    anime_id: Mapped[int] = mapped_column(Integer, ForeignKey("anime.id", ondelete="CASCADE"), nullable=False, index=True)
    mal_id: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    mal_url: Mapped[str] = mapped_column(String, nullable=False)
    title: Mapped[str] = mapped_column(String, nullable=False)
    name_eng: Mapped[str | None] = mapped_column(String)
    name_jap: Mapped[str | None] = mapped_column(String)
    other_names: Mapped[list[str] | None] = mapped_column(JSONB, default=list)
    media_type: Mapped[MediaType] = mapped_column(Enum(MediaType), nullable=False)
    relation_type: Mapped[RelationType] = mapped_column(Enum(RelationType), nullable=False)
    age_rating: Mapped[AgeRating | None] = mapped_column(Enum(AgeRating, values_callable=enum_values))
    description: Mapped[str | None] = mapped_column(String)
    original_source: Mapped[OriginalSource | None] = mapped_column(Enum(OriginalSource, values_callable=enum_values))
    cover_image: Mapped[str | None] = mapped_column(String)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    scored_by: Mapped[int] = mapped_column(Integer, nullable=False)
    episodes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    anime_season_name: Mapped[SeasonType | None] = mapped_column(Enum(SeasonType), nullable=True)
    anime_season_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    airing_status: Mapped[str] = mapped_column(String, nullable=False)
    # Either date is NULL where MAL gives only its year: docs/features/scraping.md, "Value translation".
    aired_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    aired_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    aired_to_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration: Mapped[str | None] = mapped_column(String, nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)

    @hybrid_property
    def age_rating_numeric(self) -> int | None:
        return AGE_RATING_TIERS[self.age_rating] if self.age_rating is not None else None

    # `inplace.expression` on a differently-named function, not a second
    # `def age_rating_numeric`: the two-same-names form reads as a redefinition to
    # every type checker. The hybrid still publishes under the property's name.
    @age_rating_numeric.inplace.expression
    @classmethod
    def _age_rating_numeric_expression(cls) -> SQLColumnExpression[int | None]:
        # Explicit WHEN comparisons, not the `case(mapping, value=...)` shorthand —
        # rules/database.md.
        return case(*[(cls.age_rating == rating, tier) for rating, tier in AGE_RATING_TIERS.items()])

    @hybrid_property
    def total_watch_time(self) -> int | None:
        if self.episodes and self.duration_seconds:
            return self.episodes * self.duration_seconds
        return None

    @total_watch_time.inplace.expression
    @classmethod
    def _total_watch_time_expression(cls) -> SQLColumnExpression[int | None]:
        return case(
            (
                (cls.episodes.isnot(None) & cls.duration_seconds.isnot(None)),
                cls.episodes * cls.duration_seconds
            ),
            else_=None  # Changeable default value for total_watch_time = None
        )

    @hybrid_property
    def premiere_day(self) -> date | None:
        """The day this media premiered, else the first of its year. For ages, cadences and orders,
        which need a day where MAL gives none; never shown, since that January 1st is no date
        of MAL's."""
        if self.aired_from or self.anime_season_year is None:
            return self.aired_from
        return date(self.anime_season_year, 1, 1)

    @premiere_day.inplace.expression
    @classmethod
    def _premiere_day_expression(cls) -> SQLColumnExpression[date | None]:
        return func.coalesce(cls.aired_from, func.make_date(cls.anime_season_year, 1, 1), type_=Date)

    @hybrid_property
    def is_rateable(self) -> bool:
        """Whether this media can carry a rating at all — episode 1 has to have aired.

        One definition in both dialects, because it is needed in each:
        `rating_service._upsert_single_rating` refuses a *fresh* rating on anything
        else, and the rated-coverage counts in `RatingDAO.get_anime_coverage` scope
        their denominator to it. A tier must never be able to promise a state the
        rating endpoint would reject.

        Excluding the one refused status rather than listing the ones it accepts is
        deliberate: `mal_scraper` maps the statuses it knows and passes anything
        else through verbatim, so an unrecognised future value reads as rateable
        rather than silently becoming un-rateable everywhere at once.
        """
        return self.airing_status != AIRING_STATUS_NOT_YET_AIRED

    @is_rateable.inplace.expression
    @classmethod
    def _is_rateable_expression(cls) -> SQLColumnExpression[bool]:
        return cls.airing_status != AIRING_STATUS_NOT_YET_AIRED

    __table_args__ = (
        CheckConstraint(
            "anime_season_year >= 1900 AND anime_season_year <= 2200",
            name="check_season_year_4_digits"
        ),
        CheckConstraint(
            "anime_season_name IS NULL OR anime_season_year IS NOT NULL",
            name="check_season_name_has_year",
        ),
        CheckConstraint(
            "aired_from IS NULL OR anime_season_name IS NOT NULL",
            name="check_aired_from_has_season",
        ),
        CheckConstraint("aired_to IS NULL OR aired_to_year IS NULL", name="check_one_aired_to"),
        CheckConstraint("aired_to_year >= 1900 AND aired_to_year <= 2200", name="check_aired_to_year_4_digits"),
    )

    # Relationships
    anime: Mapped["Anime"] = relationship("Anime", back_populates="media", lazy="raise")
    ratings: Mapped[list["Ratings"]] = relationship("Ratings", back_populates="media", cascade="all, delete-orphan", lazy="raise")
    watchlist: Mapped[list["Watchlist"]] = relationship("Watchlist", back_populates="media", cascade="all, delete-orphan", lazy="raise")
    media_genre: Mapped[list["MediaGenre"]] = relationship("MediaGenre", back_populates="media", cascade="all, delete-orphan", lazy="raise")
    media_studio: Mapped[list["MediaStudio"]] = relationship("MediaStudio", back_populates="media", cascade="all, delete-orphan", lazy="raise")
    media_search: Mapped[list["MediaSearch"]] = relationship("MediaSearch", back_populates="media", cascade="all, delete-orphan", lazy="raise")
    # One-to-one freshness sidecar. See AnimeFreshness for rationale.
    freshness: Mapped["MediaFreshness | None"] = relationship(
        "MediaFreshness",
        back_populates="media",
        cascade="all, delete-orphan",
        uselist=False,
        lazy="raise",
    )
    # One-to-one MAL relation-edges sidecar. See MediaRelationEdges for rationale.
    relation_edges: Mapped["MediaRelationEdges | None"] = relationship(
        "MediaRelationEdges",
        back_populates="media",
        cascade="all, delete-orphan",
        uselist=False,
        lazy="raise",
    )

# Index to optimize queries filtering or ordering by season year and name
Index(
    "ix_media_year_season",
    Media.anime_season_year,
    Media.anime_season_name,
)

# For `AnimeDAO.select_due_media_for_sweep`'s airing tier (`_media_sweep_atoms`), and
# partial — "Currently Airing" is a small slice of the catalog, so the index stays a
# fraction of a full one on anime_id.
Index(
    "ix_media_airing_now",
    Media.anime_id,
    postgresql_where=text("airing_status = 'Currently Airing'"),
)
# For passes over every anime's main story (`search_filters.with_sequels`, for one), which read
# this index alone. The main story is `MAIN_STORY_RELATIONS`, so don't make it partial on Main.
Index(
    "ix_media_anime_id_relation_type",
    Media.anime_id,
    Media.relation_type,
)
