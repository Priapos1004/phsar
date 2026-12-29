from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.schemas.common_schema import DbText

TagName = Annotated[DbText, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
TagColor = Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$", max_length=7, to_lower=True)]


class TagCreate(BaseModel):
    name: TagName
    color: TagColor


class TagUpdate(BaseModel):
    """Partial update — only the provided fields change. Blocked entirely for the
    default tag in the service."""
    name: TagName | None = None
    color: TagColor | None = None


class TagOut(BaseModel):
    uuid: UUID
    name: str
    color: str
    is_default: bool
    # entry_count = watchlist entries under this tag (media); anime_count = distinct
    # anime among them (drives the removal-count guard for empty/delete). Not ORM
    # columns — set by the service from a grouped count query.
    entry_count: int = 0
    anime_count: int = 0
    created_at: datetime
    modified_at: datetime

    model_config = ConfigDict(from_attributes=True)
