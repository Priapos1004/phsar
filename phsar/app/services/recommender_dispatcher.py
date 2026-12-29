"""Dispatcher for the `recommender_refresh` JobKind: replay every stored ranking in full, one user
at a time (docs/features/recommender.md, "The nightly refresh")."""

import logging
import traceback
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.maintenance import restores
from app.exceptions import (
    CouldNotValidateCredentialsError,
    DatabaseRestoredError,
    RecommenderRefreshStoppedError,
)
from app.models.job import Job
from app.services import recommender_audit, recommender_service
from app.services.progress_reporter import ProgressReporter
from app.services.recommender_service import recommendation_dao

logger = logging.getLogger(__name__)
_APP = str(Path(__file__).resolve().parents[1])


async def recommender_refresh_dispatcher(session: AsyncSession, job: Job) -> dict[str, Any]:
    """Raises `RecommenderRefreshStoppedError` when it stops, `DatabaseRestoredError` when a restore
    overtook it."""
    progress = ProgressReporter(job.id)
    restores_before = restores()
    users = await recommendation_dao.ranked_users(session)
    cat = await recommender_service.load_catalogue(session)
    total, streak = len(users), 0
    failed: list[dict[str, str]] = []
    audits: list[recommender_audit.UserAudit] = []
    for done, user in enumerate(users):
        await progress.update(stage="Refreshing rankings", items_done=done, items_total=len(users))
        try:
            # The users and catalogue read above are the replaced database's after a restore. Checked
            # once the transaction holds its connection (`maintenance.restores`), which `refresh` keeps
            # to its one commit.
            await session.connection()
            if restores() != restores_before:
                raise DatabaseRestoredError()
            audit = await recommender_service.refresh(session, user.id, cat)
        except Exception as e:
            await session.rollback()
            if restores() != restores_before:  # the restore's doing, not the user's
                raise DatabaseRestoredError(_summary(total, failed, audits)) from e
            if isinstance(e, CouldNotValidateCredentialsError):
                # The user deleted their account since the list was read. Out of the total too: the job's
                # page reads whoever is neither refreshed nor failed as cut off by a stop.
                total -= 1
                continue
            logger.exception("Recommender refresh failed for user %s", user.id)
            failed.append(_failure(user.uuid, e))
            streak += 1
            if streak == 2:
                raise RecommenderRefreshStoppedError(_summary(total, failed, audits)) from e
        else:
            audits.append(audit)
            streak = 0
    # The last user's commit can land in the database a restore then replaced.
    if restores() != restores_before:
        raise DatabaseRestoredError(_summary(total, failed, audits))
    await progress.update(stage="Done", items_done=len(users), items_total=len(users), force=True)
    return _summary(total, failed, audits)


def _summary(users: int, failed: list[dict[str, str]], audits: list[recommender_audit.UserAudit]) -> dict[str, Any]:
    """A stopped job's too, its audit over the users refreshed before it stopped."""
    return {"users": users, "refreshed": len(audits), "failed_users": failed, **recommender_audit.summarize(audits)}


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
