"""A ranked anime's verdict and reasons, as a search under the `for_you` sort carries them: the
stored `recommender_compute.Tile` with its ids read into names (`RecommendationDAO.reasons`).
The frontend words each line from its facts."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.models.recommendation import HotReason, RecommendationVerdict


class Timing(BaseModel):
    """Set when a concept's dueness alone passes the line floor: the clock of the value that
    dominates it, so a timing effect never reads as taste (`recommender_compute._timing`)."""
    facet: Literal[
        "genre", "sector", "region", "length", "list", "mal", "release", "finale_fresh", "finale_sequel",
        "continuation",
    ]
    multiplier: float  # the dueness alone
    ago: int | None  # anime since that value was last picked; None when never, or only in the import
    in_import: bool  # picked only in the import
    band: list[int] | None = None  # mal: the Top N% band, [from, to]; None when unscored
    genre: str | None = None
    continuation: bool | None = None  # continuation: picked a continuation, not a fresh start
    first_year: int | None = None  # release: the start years the kernel counts as this one
    last_year: int | None = None


class _Line(BaseModel):
    family: Literal["list", "timing", "taste", "quality", "length"]  # `recommender_compute.FAMILY`
    multiplier: float  # how much likelier this concept makes the pick
    timing: Timing | None = None


class WatchlistLine(_Line):
    concept: Literal["watchlist"]
    priority: int  # 1 high, 2 medium, 3 low; 0 unlisted
    list_name: str | None = None  # None when unlisted, or when the entry's list was deleted
    listed_ago: int | None = None  # anime since it was listed or its priority last raised


class ContinuationLine(_Line):
    concept: Literal["continuation"]
    continues: bool
    last_watched_ago: int | None = None  # anime since the franchise was last watched
    in_import: bool = False  # last watched in the import


class FinaleLine(_Line):
    concept: Literal["finale"]
    days: int  # since the finale, negative while it is days ahead


class ReleaseLine(_Line):
    concept: Literal["release"]
    year: int


class GenreLine(_Line):
    concept: Literal["genre"]
    genres: list[str]  # the anime's genres that weigh most


class GalaxyLine(_Line):
    concept: Literal["galaxy"]
    sector: str | None  # None once a refit has replaced the group
    region: str | None


class LengthLine(_Line):
    concept: Literal["length"]
    hours: float  # what picking it commits to


class MalLine(_Line):
    concept: Literal["mal"]
    top_percent: int | None


class PredictedScoreLine(_Line):
    concept: Literal["predicted_score"]
    percentile: float  # among the user's own scores
    own: bool  # a continuation: the user's own score so far, not a prediction


class FavouriteLine(_Line):
    concept: Literal["favourite"]
    anime: UUID | None  # the favourite it sits near; None once that anime is gone
    title: str | None  # in the reader's title language


class HiddenGemLine(_Line):
    concept: Literal["hidden_gem"]
    score: float
    votes: int


class NextPartLine(_Line):
    concept: Literal["next_part"]
    rate: float  # how often the user goes straight on to a next part


ReasonLine = Annotated[
    WatchlistLine | ContinuationLine | FinaleLine | ReleaseLine | GenreLine | GalaxyLine | LengthLine | MalLine
    | PredictedScoreLine | FavouriteLine | HiddenGemLine | NextPartLine,
    Field(discriminator="concept"),
]


class RecommendationOut(BaseModel):
    verdict: RecommendationVerdict
    held: bool  # in the hot tier: ranked after the rest, the user's hot level holding it back
    hot: list[HotReason]  # why it reads hot, whatever the level, in `HOT_REASONS`' order; empty when it doesn't
    lines: list[ReasonLine]


NotRanked = Literal["off_map", "unaired", "waiting", "finished", "dropped"]


class AnimeRecommendation(BaseModel):
    """The anime page's dot: the anime in the caller's ranking or, when it is not ranked, why
    (`recommender_service.for_anime`). Exactly one is set."""
    recommendation: RecommendationOut | None = None
    not_ranked: NotRanked | None = None
