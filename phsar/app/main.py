import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.middleware.body_limit import RequestBodyLimitMiddleware
from starlette.middleware.errors import ServerErrorMiddleware

from app.core.config import settings
from app.core.db import async_session_maker
from app.core.logging_config import setup_logging
from app.core.maintenance import get_scheduled_at, is_maintenance_active
from app.core.maintenance_middleware import MaintenanceGateMiddleware
from app.daos.job_dao import JobDAO
from app.exceptions import PhsarBaseError
from app.models.job import JobKind
from app.seeders.anime_title_backfiller import backfill_anime_title_suffixes
from app.seeders.browse_seeder import seed_browse
from app.seeders.embedding_backfiller import backfill_embeddings, sync_vectors_and_map
from app.seeders.genre_seeder import seed_genres
from app.seeders.relation_backfiller import backfill_relations
from app.seeders.split_candidate_backfiller import backfill_split_candidates
from app.seeders.user_seeder import (
    backfill_default_tags,
    backfill_user_settings,
    purge_restricted_user_spoiler_cache,
    recheck_spoiler_visibility,
    seed_admin_user,
    seed_guest_user,
)
from app.services import backup_service
from app.services.backup_dispatcher import backup_dispatcher
from app.services.galaxy_dispatcher import galaxy_rebuild_dispatcher
from app.services.job_worker import job_worker
from app.services.merge_detection_service import backfill_merge_candidates
from app.services.recommender_dispatcher import recommender_refresh_dispatcher
from app.services.scrape_dispatcher import (
    update_sweep_dispatcher,
    user_scrape_dispatcher,
)
from app.services.seasonal_sweep_dispatcher import seasonal_sweep_dispatcher

setup_logging()
logger = logging.getLogger(__name__)


async def _post_yield_backfills() -> None:
    """Long-running catalog backfills that must not block /health.

    Also where the backup self-heal runs (`backup_service.ensure_up_to_date_backup`,
    first): `list_backups()` may shell out `pg_restore --list` once per sidecar-less
    dump, which is precisely the /health-starvation hazard this escape hatch exists
    for. The policy lives in `backup_service`; only the ORDERING belongs here.

    On the first v0.14.1 deploy against an existing v0.14.0 DB the
    relation backfiller lazy-fetches missing MediaRelationEdges from MAL
    at ~1 req/s — ~14 min for an 800-media catalog. Running synchronously
    in lifespan would starve Coolify's liveness probe and trigger a
    restart loop. Fired as `asyncio.create_task` after `yield` so the
    HTTP layer responds immediately; per-anime commit checkpoints in
    `backfill_relations` already tolerate abrupt termination.

    Merge-candidate detection runs AFTER relation backfill so it sees
    the rewritten relation types in the title-similarity signal. While
    the task is in flight, save-time merge detection (inside
    `save_search_results`) still works against the pre-backfill catalog
    — the task's tail re-runs detection at the end, so any pre-backfill
    miss self-heals.

    Each pass runs in its own session so the identity map doesn't grow
    across the catalog-wide scans — the relation backfill loads every
    Anime + Media + sidecar, and reusing one session for all of them would
    pin ~Nx the working set in memory through the whole ~14-min cold start.

    A full re-embed (`reembed_all_embeddings`) runs ahead of the catalogue passes
    when `embeddings_are_stale` says so, so merge detection compares vectors from
    one model.
    """
    # The self-heal runs FIRST: every pass below is an idempotent derived-data repair
    # that re-runs each boot, so a dump taken before them loses nothing recoverable,
    # while one taken after couldn't recover from a backfill that damaged data.
    # Concurrency is fine — pg_dump's MVCC snapshot lands in ~1s, while the relation
    # backfiller is still on its first MAL call.
    #
    # Its OWN try/except: the only pass that touches the filesystem and shells out,
    # so an unwritable BACKUP_DIR must not abort relation, merge and split detection.
    try:
        await backup_service.ensure_up_to_date_backup()
    except Exception:
        logger.exception("Backup self-heal failed — catalog backfills continue")

    # Its OWN try/except: a re-embed failure is the model or the database, so it hits
    # every row — the backfills below must still run, and the next boot retries.
    try:
        async with async_session_maker() as session:
            await sync_vectors_and_map(session)
    except Exception:
        logger.exception("Re-embed or galaxy map check failed — catalog backfills continue")

    try:
        if settings.RELATION_BACKFILL_ON_STARTUP:
            async with async_session_maker() as session:
                await backfill_relations(session)
        async with async_session_maker() as session:
            await backfill_merge_candidates(session)
            await session.commit()
        async with async_session_maker() as session:
            # Split-detection runs LAST so it sees the rewritten relation
            # types from relation_backfiller AND any merges resolved by
            # backfill_merge_candidates collapsed pairs (which removes
            # would-be duplicate split-candidates). When the per-anime
            # hook inside relation_backfiller already covered every row,
            # this is a no-op pass — upsert_pending is idempotent on
            # identical cluster payloads.
            await backfill_split_candidates(session)
            await session.commit()
    except asyncio.CancelledError:
        logger.info("Post-yield backfill cancelled by shutdown")
        raise
    except Exception:
        logger.exception("Post-yield backfill failed — catalog hygiene incomplete")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("🚀 Starting up FastAPI app")
    # Paired with the set_maintenance flip log: ops can grep these two
    # to tell "container restarted" from "flag stuck across restarts".
    logger.info(
        "Maintenance state at startup: active=%s, scheduled_at=%s",
        is_maintenance_active(), get_scheduled_at(),
    )

    async with async_session_maker() as session:
        await seed_genres(session)
        await seed_browse(session)
        await session.commit()
        await seed_admin_user(session)
        await seed_guest_user(session)
        await backfill_user_settings(session)
        await backfill_default_tags(session)
        await recheck_spoiler_visibility(session)
        await purge_restricted_user_spoiler_cache(session)
        # Title-suffix stripper runs BEFORE the embedding backfiller so a
        # row whose suffix is stripped here gets its regenerated embedding
        # immediately. The embedding backfiller below covers the
        # missing-embedding case (new rows without a search row); these
        # two passes are independent.
        await backfill_anime_title_suffixes(session)
        await backfill_embeddings(session)
        # Mark anything left in `running` as failed — the previous process
        # died mid-job, so the row is stale. User retries from the bell.
        reaped = await JobDAO().reap_orphans(session)
        if reaped:
            await session.commit()
            logger.warning("Reaped %d orphan running jobs from previous process", reaped)

    job_worker.register_dispatcher(JobKind.user_scrape, user_scrape_dispatcher)
    job_worker.register_dispatcher(JobKind.update_sweep, update_sweep_dispatcher)
    job_worker.register_dispatcher(JobKind.seasonal_sweep, seasonal_sweep_dispatcher)
    # Same dispatcher — it targets the current vs next season off job.kind.
    job_worker.register_dispatcher(JobKind.upcoming_sweep, seasonal_sweep_dispatcher)
    job_worker.register_dispatcher(JobKind.backup, backup_dispatcher)
    job_worker.register_dispatcher(JobKind.galaxy_rebuild, galaxy_rebuild_dispatcher)
    job_worker.register_dispatcher(JobKind.recommender_refresh, recommender_refresh_dispatcher)
    await job_worker.start()

    backfill_task = asyncio.create_task(_post_yield_backfills())

    yield  # Startup complete — /health responds even while backfill runs

    backfill_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await backfill_task
    # Any non-cancellation exception was already logged by the task's
    # own except clause; letting it propagate here would just abort
    # shutdown after job_worker.stop() never ran, so we trust the task
    # to log and swallow.
    await job_worker.stop()
    logger.info("🛑 Shutting down FastAPI app")

async def _server_error(request: Request, exc: Exception) -> JSONResponse:
    # Fixed: the exception's own text could carry internals.
    return JSONResponse(status_code=500, content={"detail": "Something went wrong on the server."})


def create_app() -> FastAPI:
    app = FastAPI(
        title="phsar - Anime Ratings",
        version="1.0.0",
        lifespan=lifespan,
        # Nothing reads OpenTelemetry here, so FastAPI's request telemetry would only wrap every
        # request in calls into opentelemetry-api's internals, which a release of it can break.
        telemetry={"tracing": False, "metrics": False, "logs": False},
    )

    # Order matters: app.add_middleware insert(0, ...)s, so the LAST one
    # registered ends up OUTERMOST. We need CORS outside the maintenance
    # gate so 503 short-circuits still carry Access-Control-Allow-Origin —
    # otherwise cross-origin fetch() rejects with a TypeError instead of a
    # 503 response, and the frontend's catch falls into the generic
    # "unexpected error" branch instead of the maintenance-banner branch.
    #
    # GZip sits BETWEEN the two, so CORS stays outermost and the invariant
    # above holds. The JSON list endpoints compress ~7x (they're long runs of
    # repeated field names), which on a home connection to the VM is the
    # dominant term in their latency. `compresslevel=6` rather than starlette's
    # default 9: level 9 spends real CPU on a 2-vCPU VM for a percent or two of
    # size. `minimum_size` keeps small bodies — including the maintenance
    # gate's own 503 — passing through untouched.
    #
    # A binary endpoint whose payload is ALREADY compressed should opt out rather
    # than pay gzip for nothing. `routers/admin.download_backup` is the worked
    # example and carries the mechanism.
    #
    # Starlette answers an exception no handler claims from a ServerErrorMiddleware
    # outside all of these, so that 500 misses CORS too. A second one right inside
    # CORS answers first, then re-raises, so the outer one still has the server
    # log the traceback.
    # `exception_handler(Exception)` can't do it: Starlette gives that handler to
    # the outer one.
    #
    # A body is read before the login check, so without a limit anyone could fill the memory.
    # Innermost, so that the maintenance gate still answers its 503 to a larger one. FastAPI's
    # app-wide `max_body_size` would answer outside the gate and CORS.
    app.add_middleware(RequestBodyLimitMiddleware, max_body_size=1024 * 1024)
    app.add_middleware(MaintenanceGateMiddleware)
    app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=6)
    app.add_middleware(ServerErrorMiddleware, handler=_server_error)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        # Browsers hide these from cross-origin fetch() unless they're exposed. The
        # frontend's downloadBlob reads them, and says why.
        expose_headers=["Content-Disposition", "Content-Encoding"],
    )

    @app.exception_handler(PhsarBaseError)
    async def phsar_exception_handler(request: Request, exc: PhsarBaseError):
        return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})

    # FastAPI's own 422 echoes the refused input, which ends in a 500 when JSON or UTF-8 can't
    # hold it, such as a NaN or a lone surrogate.
    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        # Capped: a body of unknown keys gets one error for each, many times its own size.
        detail = [{key: error[key] for key in ("type", "loc", "msg")} for error in exc.errors()[:20]]
        return JSONResponse(status_code=422, content={"detail": detail})

    # Local import to avoid early dependency resolution in tests
    from app.routers import (
        admin,
        auth,
        browse,
        filters,
        jobs,
        library,
        maintenance,
        media,
        ratings,
        search,
        users,
        watchlist,
    )

    app.include_router(admin.router)
    app.include_router(auth.router)
    app.include_router(browse.router)
    app.include_router(filters.router)
    app.include_router(jobs.router)
    app.include_router(library.router)
    app.include_router(maintenance.router)
    app.include_router(media.router)
    app.include_router(ratings.router)
    app.include_router(search.router)
    app.include_router(users.router)
    app.include_router(watchlist.router)

    @app.get("/")
    async def root():
        return {"message": "Anime API is live :-)"}

    @app.get("/health")
    async def health():
        # Short-circuit the normal get_db dependency and time-box the ping
        # ourselves — asyncpg's connect timeout is ~60s, which makes Coolify's
        # liveness probe slow-503 during transient DB unavailability instead
        # of fast-503. A bounded ping keeps liveness responsive.
        async def _ping_db() -> bool:
            async with async_session_maker() as session:
                await session.execute(text("SELECT 1"))
                return True

        try:
            db_ok = await asyncio.wait_for(_ping_db(), timeout=2.0)
        except Exception:
            db_ok = False
        return JSONResponse(
            status_code=200 if db_ok else 503,
            content={
                "status": "ok" if db_ok else "degraded",
                "version": settings.APP_VERSION,
                "db": "ok" if db_ok else "error",
            },
        )

    return app

app = create_app()