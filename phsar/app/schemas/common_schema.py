from datetime import UTC, datetime
from typing import Annotated, TypeVar
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    StringConstraints,
    field_validator,
)
from pydantic_core import PydanticCustomError

# Postgres text holds no null byte. Any constraint also makes Pydantic refuse a lone surrogate,
# which UTF-8 can't encode. A field adds its own length.
DbText = Annotated[str, StringConstraints(pattern=r"^[^\x00]*$")]
DbInt = Annotated[int, Field(ge=0, le=2**31 - 1)]
# Near Python's first or last year, converting the time zone overflows. Pydantic leaves a date's range
# out of the API docs, so the type adds it.
_EARLIEST, _END = datetime(1900, 1, 1, tzinfo=UTC), datetime(2201, 1, 1, tzinfo=UTC)
DbDatetime = Annotated[datetime, Field(
    ge=_EARLIEST, lt=_END,
    json_schema_extra={"formatMinimum": _EARLIEST.isoformat(), "formatExclusiveMaximum": _END.isoformat()},
)]
# The range also refuses NaN and infinity.
Score = Annotated[float, Field(ge=0, le=10)]
_T = TypeVar("_T")
# Far more than a page or a search picks. Unbounded, a URL holds enough seasons that Postgres refuses
# the query as too complex.
CappedList = Annotated[list[_T], Field(max_length=100)]

# A blank note is none: a query for notes counts every one that isn't null.
NoteText = Annotated[
    DbText, StringConstraints(strip_whitespace=True, max_length=1000), AfterValidator(lambda note: note or None),
]
# Typed by the caller to confirm an action.
ConfirmText = Annotated[DbText, Field(max_length=200)]

BULK_MEDIA_LIMIT = 50


class BulkMediaUuids(BaseModel):
    """Shared base for bulk media operations (ratings + watchlist): validates the
    media_uuids list (1..BULK_MEDIA_LIMIT) and drops its repeats."""
    # `maxItems` only documents the maximum; `check_count` enforces it, with a message for the user.
    media_uuids: list[UUID] = Field(min_length=1, json_schema_extra={"maxItems": BULK_MEDIA_LIMIT})

    @field_validator("media_uuids", mode="before")
    @classmethod
    def check_count(cls, v: object) -> object:
        # Runs before the items are read, or each bad one would be an error of its own. Not a
        # bare ValueError, whose message reaches the user with Pydantic's "Value error, " prefix.
        if isinstance(v, list) and len(v) > BULK_MEDIA_LIMIT:
            raise PydanticCustomError(
                "too_many_media",
                "Cannot bulk-operate on more than {limit} media at once",
                {"limit": BULK_MEDIA_LIMIT},
            )
        return v

    @field_validator("media_uuids")
    @classmethod
    def drop_repeats(cls, v: list[UUID]) -> list[UUID]:
        return list(dict.fromkeys(v))
