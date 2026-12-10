"""The settings' history, written only by the `user_settings_events_log` trigger:
docs/features/recommender.md, "The settings' history"."""

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class UserSettingsEvent(BaseModel):
    """A setting reaching a value: `setting` is its `user_settings` column, `value` the value as
    JSON, `at` when it was reached."""

    __tablename__ = "user_settings_events"

    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    setting: Mapped[str] = mapped_column(String, nullable=False)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


# The trigger's lookup of one setting's latest events, and a user's history of one setting.
Index("ix_user_settings_events_user_setting_at", UserSettingsEvent.user_id, UserSettingsEvent.setting, UserSettingsEvent.at)
