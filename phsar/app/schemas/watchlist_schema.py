from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator

from app.schemas.common_schema import BulkMediaUuids


class WatchlistBase(BaseModel):
    """Shared core watchlist fields. priority + tag are non-optional (the UI defaults
    priority to 3 and preselects the default tag), so a value is always stored."""
    priority: int = 3
    note: str | None = None
    tag_uuid: UUID

    @field_validator("priority")
    @classmethod
    def priority_in_range(cls, v: int) -> int:
        if not 1 <= v <= 3:
            raise ValueError("Priority must be between 1 (high) and 3 (low)")
        return v

    @field_validator("note")
    @classmethod
    def note_max_length(cls, v: str | None) -> str | None:
        if v is not None and len(v) > 1000:
            raise ValueError("Note must be at most 1000 characters")
        return v


class WatchlistCreate(WatchlistBase):
    pass


class TagMini(BaseModel):
    """The tag shape embedded in a watchlist entry response."""
    uuid: UUID
    name: str
    color: str

    model_config = ConfigDict(from_attributes=True)


class WatchlistOut(BaseModel):
    uuid: UUID
    priority: int
    note: str | None
    tag: TagMini
    media_uuid: UUID
    media_title: str
    media_cover_image: str | None
    anime_uuid: UUID
    anime_title: str
    created_at: datetime
    modified_at: datetime


class MediaWatchlistEntry(BaseModel):
    """`GET /watchlist/media`: the caller's entry for one media, null when not
    watchlisted."""
    entry: WatchlistOut | None


class WatchlistAnimeEntries(BaseModel):
    """An anime's entries plus the media a bulk note over the requested selection would
    land on (`filter_service.select_note_target_index`)."""
    entries: list[WatchlistOut]
    note_target_media_uuid: UUID


class WatchlistItem(BaseModel):
    """Wide projection for the /watchlist overview page (list + grid derived from one
    fetch). Every field is a scalar, which is what lets
    WatchlistDAO.get_all_for_items fetch the whole set as one flat projection
    (genres/studios as aggregated arrays) with no ORM hydration — keep it that way,
    since a field needing a relationship traversal would reintroduce the
    per-collection round trips."""
    uuid: UUID
    media_uuid: UUID
    anime_uuid: UUID
    media_title: str
    media_name_eng: str | None
    media_name_jap: str | None
    anime_title: str
    anime_name_eng: str | None
    anime_name_jap: str | None
    media_cover_image: str | None
    anime_cover_image: str | None
    priority: int
    note: str | None
    tag_uuid: UUID
    tag_name: str
    tag_color: str
    relation_type: str
    anime_season_name: str | None
    anime_season_year: int | None
    mal_id: int
    # --- Readiness inputs; `watchlist_dao.franchise_signals` argues their scopes ---
    # This media's own state, and the caller's rating on it (None = never rated).
    airing_status: str
    watch_status: str | None
    # Per-anime, not per-entry: is anything airing now, and the earliest announced
    # season the franchise waits for, as a sortable `year * 10 + season rank` (None when
    # none is dated). The client compares that key against the one it builds for next season.
    franchise_airing: bool
    franchise_upcoming_key: int | None
    # Per-media genres, studios and source so the Statistics subtab can tally its
    # top lists client-side off this one fetch.
    genres: list[str]
    studios: list[str]
    original_source: str | None
    # The Media.total_watch_time hybrid (episodes × duration_seconds) — reused rather
    # than shipping the two factors for the client to multiply.
    total_watch_time: int | None
    added_at: datetime  # `watchlist_dao.added_at`
    modified_at: datetime


class WatchlistBulkCreate(WatchlistBase, BulkMediaUuids):
    """Bulk add/update. Priority + list apply to every selected media; the note goes on
    the chronologically-first main media only — the mirror of RatingBulkCreate, which
    places its note on the last main."""
    pass


class WatchlistBulkDelete(BulkMediaUuids):
    pass


class WatchlistMediaTag(BaseModel):
    """One watchlisted media + the tag it's under — carries the tag so the bookmark
    icon renders in the tag's color, and the anime_uuid so the frontend can aggregate
    an anime's distinct tag colors (a gradient when it spans multiple tags)."""
    media_uuid: UUID
    anime_uuid: UUID
    tag_uuid: UUID
    tag_name: str
    tag_color: str
    priority: int
    added_at: datetime  # `watchlist_dao.added_at`


class WatchlistMediaTags(BaseModel):
    """The icon-state set: every watchlisted media with its tag (mirrors the
    spoiler-visibility set, plus the tag for coloring)."""
    entries: list[WatchlistMediaTag]
