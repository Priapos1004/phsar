"""Dispatcher for the `recommender_refresh` JobKind: replay every stored ranking in full, one user
at a time (docs/features/recommender.md, "Serving")."""

import logging
import traceback
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import RecommenderRefreshStoppedError
from app.models.job import Job
from app.services import recommender_service
from app.services.progress_reporter import ProgressReporter
from app.services.recommender_service import recommendation_dao

logger = logging.getLogger(__name__)
_APP = str(Path(__file__).resolve().parents[1])


async def recommender_refresh_dispatcher(session: AsyncSession, job: Job) -> dict[str, Any]:
    """Raises `RecommenderRefreshStoppedError` when it stops."""
    progress = ProgressReporter(job.id)
    users = await recommendation_dao.ranked_users(session)
    cat = await recommender_service.load_catalogue(session)
    refreshed = streak = 0
    failed: list[dict[str, str]] = []
    for done, user in enumerate(users):
        await progress.update(stage="Refreshing rankings", items_done=done, items_total=len(users))
        try:
            await recommender_service.refresh(session, user.id, cat)
        except Exception as e:
            await session.rollback()
            logger.exception("Recommender refresh failed for user %s", user.id)
            failed.append(_failure(user.uuid, e))
            streak += 1
            if streak == 2:
                raise RecommenderRefreshStoppedError(_summary(len(users), refreshed, failed)) from e
        else:
            refreshed += 1
            streak = 0
    await progress.update(stage="Done", items_done=len(users), items_total=len(users), force=True)
    return _summary(len(users), refreshed, failed)


def _summary(users: int, refreshed: int, failed: list[dict[str, str]]) -> dict[str, Any]:
    return {"users": users, "refreshed": refreshed, "failed_users": failed}


def _failure(user_uuid: UUID, e: Exception) -> dict[str, str]:
    """A failed user as the job's detail page reads it: by uuid (rules/backend.md, "The admin
    panel shows aggregates"), with the error — its type first, which
    the Jobs Log groups by — and the innermost line of the app's own code it passed through, since
    one inside numpy says little about what broke."""
    frames = traceback.extract_tb(e.__traceback__)
    frame = next((f for f in reversed(frames) if f.filename.startswith(_APP)), frames[-1])
    return {
        "user_uuid": str(user_uuid), "error": f"{type(e).__name__}: {e}"[:500],
        "at": f"{Path(frame.filename).name}:{frame.lineno}",
    }
