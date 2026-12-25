"""Admin router root — mounts the focused sub-routers under `/admin`.

This file owns the registration-token CRUD and the backups CRUD (list /
create / download / delete / restore / upload). Cron-authed scheduler
endpoints live in `admin_jobs.py` (mounted as a sub-router) and merge-
candidate review lives in `admin_merge.py`.

The split keeps each surface under ~150 lines so future agents don't
scroll past three unrelated admin concerns to find the fourth.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, Request, status
from fastapi.responses import FileResponse
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile
from starlette.requests import ClientDisconnect

from app.core.dependencies import get_db, require_roles
from app.exceptions import InvalidBackupUploadError
from app.models.job import JobKind, JobStatus
from app.models.users import RoleType
from app.routers.admin_completion import router as admin_completion_router
from app.routers.admin_delete import router as admin_delete_router
from app.routers.admin_galaxy import router as admin_galaxy_router
from app.routers.admin_jobs import router as admin_jobs_router
from app.routers.admin_merge import router as admin_merge_router
from app.routers.admin_split import router as admin_split_router
from app.schemas import admin_schema, auth_schema, backup_schema, job_schema
from app.schemas.common_schema import DbDatetime, DbInt, DbText
from app.services import (
    admin_service,
    admin_stats_service,
    auth_service,
    backup_service,
)

router = APIRouter(prefix="/admin", tags=["admin"])

require_admin = require_roles(RoleType.Admin)


@router.get("/registration-tokens", response_model=list[admin_schema.RegistrationTokenListItem])
async def list_registration_tokens(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_admin),
):
    return await admin_service.list_registration_tokens(db)


@router.post("/registration-tokens", response_model=auth_schema.RegistrationTokenResponse)
async def create_registration_token(
    data: admin_schema.RegistrationTokenCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_admin),
):
    new_token = await auth_service.create_registration_token(
        data.role, current_user, db, expires_in_days=data.expires_in_days.value,
    )
    return auth_schema.RegistrationTokenResponse(
        token=new_token.token,
        role=new_token.role,
        created_by=current_user.username,
        expires_on=new_token.expires_on,
    )


@router.delete("/registration-tokens", status_code=status.HTTP_204_NO_CONTENT)
async def delete_registration_token(
    uuid: UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_admin),
):
    await admin_service.delete_registration_token(db, uuid)


@router.get("/stats/overview", response_model=admin_schema.AdminOverviewStats)
async def get_stats_overview(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_admin),
):
    """Aggregate stats for the admin Overview tab. Catalog totals,
    per-kind job health, and 7-day activity counters."""
    return await admin_stats_service.get_overview_stats(db)


@router.get("/curation/pending-counts", response_model=admin_schema.CurationPendingCounts)
async def get_curation_pending_counts(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_admin),
):
    """Pending merge + split candidate counts for the admin bell's
    pinned reminder. The bell polls this each tick (admin-only, so a
    regular user's bell isn't paying for these queries) — separate
    endpoint from the list ones because the list calls eager-load
    anime + media + sidecars for the curation cards, way more than
    the bell needs."""
    return await admin_stats_service.get_curation_pending_counts(db)


@router.get("/jobs", response_model=job_schema.AdminJobsPage)
async def list_jobs(
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_admin),
    status: JobStatus | None = Query(default=None),
    kind: JobKind | None = Query(default=None),
    user_id: DbInt | None = None,
    created_after: DbDatetime | None = None,
    created_before: DbDatetime | None = None,
    parent_uuid: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    offset: DbInt = 0,
):
    """Paginated all-jobs list for the admin Jobs Log tab. Newest-first
    by created_at. The frontend renders this directly — no client-side
    re-sort. `limit` capped at 500 so an admin expanding a full seasonal
    sweep (≈hundreds of children) can do it in one fetch without paging.

    Without `parent_uuid`, returns only root rows (parent_job_id IS NULL)
    so the main list doesn't drown in seasonal-sweep children. Set
    `parent_uuid` to expand a single seasonal_sweep row."""
    return await admin_service.list_jobs_paginated(
        db,
        status=status, kind=kind, user_id=user_id,
        created_after=created_after, created_before=created_before,
        parent_uuid=parent_uuid,
        limit=limit, offset=offset,
    )


@router.get("/jobs/detail", response_model=job_schema.AdminJobResponse)
async def get_job_for_admin(
    job_uuid: UUID,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_admin),
):
    """Admin-only single-job fetch backing the Jobs Log detail page.
    Returns the same AdminJobResponse shape the list endpoint emits so
    the frontend can route from a row directly into a detail view with
    no schema gymnastics."""
    return await admin_service.get_job_for_admin(db, job_uuid)


# Router-level admin dep — only `restore` actually reads the caller's username,
# so everything else drops the per-endpoint Depends(require_admin).
backups_router = APIRouter(prefix="/backups", dependencies=[Depends(require_admin)])

BackupFilename = Annotated[DbText, Field(max_length=200)]


@backups_router.get("", response_model=backup_schema.BackupListResponse)
async def list_backups():
    """The dump list + the live schema revision every row's `status` was judged
    against — see `BackupListResponse` for why that ships from here. The service
    builds the whole envelope so both halves come from one revision read."""
    return await backup_service.list_backups_with_revision()


@backups_router.post(
    "",
    response_model=admin_schema.JobEnqueuedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_backup(
    data: backup_schema.BackupCreateRequest | None = Body(default=None),
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_admin),
):
    """Manual backup. Enqueues a `backup` job attributed to the admin;
    the dispatcher runs pg_dump asynchronously while the admin keeps
    working. The bell tracks progress + surfaces the final filename so
    the BackupsCard can refresh its dump list on completion."""
    label = data.label if data else None
    return await backup_service.enqueue_backup_job(
        db,
        backup_schema.BackupSource.manual,
        label=label,
        requested_by_user_id=current_user.id,
    )


@backups_router.get("/download")
async def download_backup(filename: BackupFilename):
    path = backup_service.get_backup_path(filename)
    return FileResponse(
        path=path,
        media_type="application/octet-stream",
        filename=filename,
        # Opt this one response out of GZipMiddleware, which otherwise decides on
        # size + content-type alone and would stream a multi-GB `pg_dump -Fc`
        # archive through gzip. The archive is already zlib-compressed, so that
        # buys ~0% at real CPU cost on a 2-vCPU VM, and it drops Content-Length.
        # `IdentityResponder.send_with_compression` skips compression whenever a
        # content-encoding is already set. Note RFC 9110 reserves `identity` for
        # Accept-Encoding, so this is the pragmatic opt-out idiom rather than a
        # conforming header — swap it for a content-type allowlist if a proxy
        # ever objects.
        headers={"Content-Encoding": "identity"},
    )


@backups_router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def delete_backup(filename: BackupFilename):
    await backup_service.delete_backup(filename)


@backups_router.patch("", response_model=backup_schema.BackupMetadata)
async def rename_backup(
    filename: BackupFilename,
    data: backup_schema.BackupRenameRequest,
):
    """Set or clear a dump's display name. A non-empty name pins the dump
    against auto-retention; a blank name clears the pin."""
    return await backup_service.set_backup_name(filename, data.name)


@backups_router.post("/restore", response_model=backup_schema.BackupMetadata)
async def restore_backup(
    filename: BackupFilename,
    data: backup_schema.BackupRestoreRequest,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(require_admin),
):
    # Release this request's pooled connection before the service disposes the
    # whole pool; otherwise get_db's cleanup tries to rollback on a closed conn.
    await db.close()
    return await backup_service.restore_backup(
        filename=filename, confirm=data.confirm,
        caller_username=current_user.username, caller_user_id=current_user.id,
    )


# Reads the form itself, because FastAPI would read a declared one before the login check.
@backups_router.post(
    "/upload", response_model=backup_schema.BackupMetadata, max_body_size=backup_service.UPLOAD_MAX_BYTES,
)
async def upload_backup(request: Request, db: AsyncSession = Depends(get_db)):
    """Takes one dump as the `file` of a multipart form."""
    # The admin check's connection, which would stay open while the upload arrives.
    await db.close()
    try:
        async with request.form(max_files=1, max_fields=0) as form:
            file = form.get("file")
            if not isinstance(file, UploadFile):
                raise InvalidBackupUploadError("no file was sent.")
            return await backup_service.save_uploaded_backup(file)
    except ClientDisconnect as exc:
        # Nobody is left to read the answer; it keeps a closed tab out of the error log.
        raise InvalidBackupUploadError("the upload was cut short.") from exc


router.include_router(backups_router)
router.include_router(admin_jobs_router)
router.include_router(admin_merge_router)
router.include_router(admin_split_router)
router.include_router(admin_delete_router)
router.include_router(admin_completion_router)
router.include_router(admin_galaxy_router)
