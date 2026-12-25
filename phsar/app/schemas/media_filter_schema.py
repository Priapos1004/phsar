from datetime import date, datetime
from enum import Enum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core.config import settings
from app.models.media import (
    AgeRating,
    MediaType,
    OriginalSource,
    RelationType,
    SeasonType,
)
from app.models.ratings import WatchStatus
from app.schemas.recommendation_schema import RecommendationOut

# What a search filter's value may be, wherever the filters come from. Postgres text holds no
# null byte and its integer ends at 2^31 - 1: past either, the database refuses the value and
# the search would end in a 500. The score's range also refuses NaN and infinity.
_NO_NULL_BYTE = r"^[^\x00]*$"
FilterName = Annotated[str, StringConstraints(max_length=200, pattern=_NO_NULL_BYTE)]
FilterSeason = Annotated[str, StringConstraints(pattern=rf"^({'|'.join(SeasonType)}) [0-9]{{4}}$")]
FilterCount = Annotated[int, Field(ge=0, le=2**31 - 1)]
FilterScore = Annotated[float, Field(ge=0, le=10)]
FilterPercent = Annotated[int, Field(ge=1, le=100)]

# A search query, stripped wherever it enters: padding would otherwise become part of the
# title-match pattern. Capped because description search tests every word of it against every
# media's text.
SearchQuery = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200, pattern=_NO_NULL_BYTE)]


class SearchType(str, Enum):
    TITLE = "title"
    DESCRIPTION = "description"
    RATING_NOTES = "rating_notes"


class ViewType(str, Enum):
    ANIME = "anime"
    MEDIA = "media"


class SortKey(str, Enum):
    RELEVANCE = "relevance"
    TOP_RATED = "top_rated"
    SCORE = "score"
    POPULARITY = "popularity"
    ADDED = "added"
    RELEASE = "release"
    AIRED = "aired"
    TITLE = "title"
    RANDOM = "random"
    YOUR_RATING = "your_rating"
    FOR_YOU = "for_you"
    ANNOUNCED = "announced"


class SortDir(str, Enum):
    ASC = "asc"
    DESC = "desc"


# The keys that ascend unless a direction is given; the rest descend. The search menu's
# `ASCENDING_SORTS` (frontend lib/utils/search.ts) mirrors it, pinned by
# `test_the_search_menu_knows_which_sorts_ascend`.
ASCENDING_SORTS = frozenset({SortKey.TITLE, SortKey.RELEASE, SortKey.FOR_YOU})
# The keys that order one way whatever `sort_dir` says: docs/features/search.md#sorting. The
# menu's `UNDIRECTED_SORTS` mirrors it, pinned by
# `test_the_search_menu_knows_which_sorts_take_no_direction`.
UNDIRECTED_SORTS = frozenset({SortKey.RELEVANCE, SortKey.RANDOM, SortKey.FOR_YOU})


class SortValueFields(BaseModel):
    """What a search result's sort orders it by, on both grains' results — each set only
    under that sort (`filter_service.sort_values`)."""
    score_top_percent: int | None = None
    # A season or "TBA": where release places a row, or where latest aired places one that
    # neither finished nor airs.
    sort_season: str | None = None
    # Under `aired`, what places the row: the day the season it sits at ends or ended, and
    # whether that season airs now (with no date, the row sits at today). A date alone can't
    # tell a finale to come from a past one: a status MAL hasn't caught up on leaves a passed
    # `aired_to` on an airing media.
    finale_on: date | None = None
    airing_now: bool | None = None
    announced_at: datetime | None = None
    announced_type: MediaType | None = None
    your_rating: float | None = None
    # Under `for_you`: the anime's verdict and reasons, None when it is no candidate.
    recommendation: RecommendationOut | None = None


class MatchMode(str, Enum):
    """Whether a row needs one of the selected values or every one of them."""
    ANY = "any"
    ALL = "all"


class AiringScope(str, Enum):
    """Which media the airing status filter reads an anime's statuses from: every one, as its
    card shows, or the main story's alone — docs/features/search.md#anime-view-filters."""
    ALL = "all"
    MAIN = "main"


class GenreGroup(BaseModel):
    """Any or all of `include` (`mode`), and not any or not all of `exclude`
    (`exclude_mode`): "without Drama & Comedy" under `all` drops only a row carrying both."""
    model_config = ConfigDict(extra="forbid")
    mode: MatchMode = MatchMode.ALL
    include: list[FilterName] = Field(default_factory=list, max_length=settings.MAX_ITEMS)
    exclude_mode: MatchMode = MatchMode.ANY
    exclude: list[FilterName] = Field(default_factory=list, max_length=settings.MAX_ITEMS)

    @model_validator(mode="after")
    def _names_a_genre(self) -> "GenreGroup":
        # An empty group would match every row, so under `any` it would void its siblings.
        if not (self.include or self.exclude):
            raise ValueError("a genre group needs a genre to include or exclude")
        return self


# This many groups covers what a search asks for; an expression needing more is one whose
# rewrite into groups blew up, and the sheet has no room to show it either.
MAX_GENRE_GROUPS = 3


class GenreFilter(BaseModel):
    """Genre groups joined by `mode`: any of them, or every one.

    One level of groups is complete — any boolean expression over genres rewrites as an
    `any` of `all` groups, its negated genres under `exclude` — so the sheet never nests.
    `any` is the default as the reading people expect of alternatives; `all` stays for
    "one from each family" — (Shounen or Seinen) and (Fantasy or Sci-Fi) — which as
    alternatives takes a group per combination, past the cap."""
    model_config = ConfigDict(extra="forbid")
    mode: MatchMode = MatchMode.ANY
    groups: list[GenreGroup] = Field(min_length=1, max_length=MAX_GENRE_GROUPS)


class RatedState(str, Enum):
    """How far the caller has got with a row. An anime's state comes from its media's
    ratings (`rating_service._rated_state`, docs/features/ratings.md); a media's is its
    own rating's watch status, so each grain takes its own subset below."""
    NONE = "none"
    IN_PROGRESS = "in_progress"
    ON_HOLD = "on_hold"
    DROPPED = "dropped"
    MAIN = "main"
    ALL = "all"
    COMPLETED = "completed"


ANIME_RATED_STATES = frozenset({
    RatedState.NONE, RatedState.IN_PROGRESS, RatedState.ON_HOLD, RatedState.DROPPED, RatedState.MAIN, RatedState.ALL,
})
MEDIA_RATED_STATES = frozenset({RatedState.NONE, *(RatedState(status.value) for status in WatchStatus)})


class MediaSearchFilters(BaseModel):
    relation_type: list[RelationType] | None = None
    media_type: list[MediaType] | None = None
    age_rating: list[AgeRating] | None = None
    airing_status: list[FilterName] | None = None
    anime_season: list[FilterSeason] | None = None
    studio_name: list[FilterName] | None = None
    original_source: list[OriginalSource] | None = None
    genres: GenreFilter | None = None

    score_min: FilterScore | None = None
    score_max: FilterScore | None = None
    scored_by_min: FilterCount | None = None
    scored_by_max: FilterCount | None = None
    episodes_min: FilterCount | None = None
    episodes_max: FilterCount | None = None
    duration_per_episode_min: FilterCount | None = None
    duration_per_episode_max: FilterCount | None = None
    total_watch_time_min: FilterCount | None = None
    total_watch_time_max: FilterCount | None = None

    top_percent: FilterPercent | None = None
    studio_mode: MatchMode = MatchMode.ANY
    airing_scope: AiringScope = AiringScope.ALL


class CatalogueSearchFilters(MediaSearchFilters):
    """The filters only the catalogue searches take, beyond the `MediaSearchFilters`
    every filtered search shares."""
    # More than one main-story entry, or at most one (None filters nothing).
    with_sequels: bool | None = None
    # The caller's own: a union of states, listed or not, and their own score for the row
    # with its rank among theirs (None filters nothing).
    rated: list[RatedState] | None = None
    watchlisted: bool | None = None
    recommended: bool | None = None
    your_score_min: FilterScore | None = None
    your_score_max: FilterScore | None = None
    your_top_percent: FilterPercent | None = None

    @property
    def own_score_set(self) -> bool:
        """One answer for the guest gate and the lookup that resolves the bounds."""
        return any(bound is not None for bound in (self.your_score_min, self.your_score_max, self.your_top_percent))


class ExtendedMediaSearchFilters(CatalogueSearchFilters):
    query: SearchQuery = ""
    search_type: SearchType = SearchType.TITLE
    view_type: ViewType = ViewType.ANIME
    # None = the endpoints' own defaults (relevance; each key's own direction).
    sort: SortKey | None = None
    sort_dir: SortDir | None = None

    @model_validator(mode="after")
    def _keeps_its_lists_short(self) -> "ExtendedMediaSearchFilters":
        # Here and not on the search's own filters, genres aside: the cap is for the link's length.
        for name, value in self:
            if isinstance(value, list) and len(value) > settings.MAX_ITEMS:
                raise ValueError(f"{name} takes at most {settings.MAX_ITEMS} values")
        return self

class MediaFilterValues(BaseModel):
    # Categorical fields
    relation_type: list[str]
    media_type: list[str]
    age_rating: list[str]
    airing_status: list[str]
    anime_season: list[str]
    genre_name: list[str]
    studio_name: list[str]
    original_source: list[str]

    # Numerical limits
    score_min: float | None
    score_max: float | None
    scored_by_min: int | None
    scored_by_max: int | None
    episodes_min: int | None
    episodes_max: int | None
    duration_per_episode_min: int | None
    duration_per_episode_max: int | None
    total_watch_time_min: int | None
    total_watch_time_max: int | None
