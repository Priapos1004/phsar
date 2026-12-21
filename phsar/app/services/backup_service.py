import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import UploadFile
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import async_session_maker, engine
from app.core.job_versions import make_job
from app.core.maintenance import count_restore, set_maintenance
from app.daos.job_dao import JobDAO
from app.exceptions import (
    BackupDiskSpaceError,
    BackupIntegrityError,
    BackupNotFoundError,
    BackupRestoreError,
    BackupUploadTooLargeError,
    ConfirmationMismatchError,
    DuplicateBackupError,
)
from app.models.job import JobKind, JobStatus
from app.schemas.admin_schema import JobEnqueuedResponse
from app.schemas.backup_schema import (
    BackupIntegrity,
    BackupListResponse,
    BackupMetadata,
    BackupSource,
    BackupStatus,
)
from app.seeders.browse_seeder import seed_browse
from app.seeders.embedding_backfiller import sync_vectors_and_map
from app.services._pg_subprocess import kill_and_reap, run_capture
from app.services.job_worker import job_worker

logger = logging.getLogger(__name__)

# Pointer to the dump whose content matches the live DB state. Updated on
# restore AND whenever a new dump's content_hash dedupe-matches an existing
# one (at which point the existing dump is re-confirmed as "current"). Lives
# in the backup directory (not inside the DB) because a restore would
# otherwise overwrite it with whatever the dump held at its creation time.
_CURRENT_DB_FILENAME = ".current_db.json"

# pg_restore -f - emits lines whose values change per invocation even when
# the underlying DB content is identical. Stripping them gives us a content-
# only hash so dedupe catches genuine no-op backups. Two families:
#   - timestamp/version comments wrapping the dump
#   - `\restrict <token>` / `\unrestrict <token>` psql meta-commands (anti-
#     privesc guard added in pg16+), whose tokens are freshly randomized on
#     every pg_restore run
_VARIABLE_LINE_RE = re.compile(
    rb"^(?:"
    rb"-- (?:Started on|Completed on|Dumped from database version|Dumped by pg_dump version) "
    rb"|\\(?:un)?restrict "
    rb")"
)

# Filenames we accept: phsar-YYYYMMDD-HHMMSS[-suffix].dump.
# Anchored + restricted charset prevents path traversal via user-supplied filenames.
_FILENAME_PATTERN = re.compile(r"^phsar-\d{8}-\d{6}(-[a-z0-9][a-z0-9_-]*)?\.dump$")
_LABEL_SANITIZE_PATTERN = re.compile(r"[^a-z0-9_-]+")

# An Alembic revision id is a short slug (this project's are 12 hex chars; custom
# ids stay identifier-shaped). Bounded because the value is read out of a DUMP: for
# an admin-UPLOADED dump the bytes after the COPY header are external input, and we
# persist that string into the sidecar and render it in the Backups card. Anything
# unrecognizable degrades to None — i.e. "schema unknown" — rather than being stored.
_REVISION_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")

# Floor, not a percentage — free-disk percentages are misleading on large drives
# (macOS APFS can report <5% free on a 500 GB SSD with 20+ GB actually available),
# and Phsar dumps are typically well under 100 MB, so 500 MB is ample headroom.
_DISK_SPACE_REQUIRED_BYTES = 500 * 1024 * 1024

# Hard upper bound on uploaded dump size — above this we bail out mid-stream so a
# rogue admin request can't fill the backup volume (which would also knock out the
# scheduled-backup + pre-restore-snapshot paths).
_UPLOAD_MAX_BYTES = 2 * 1024 * 1024 * 1024
_UPLOAD_FREE_CHECK_EVERY_BYTES = 10 * 1024 * 1024
_UPLOAD_CHUNK_BYTES = 1024 * 1024

# Most-recent uploads to keep on disk. Uploads were previously retention-exempt
# entirely (admin-managed), but at 2 GiB per upload the volume can grow without
# bound. The pointed-at (is_current) upload is always pinned regardless of age.
_UPLOAD_RETENTION_COUNT = 5

# Most-recent pre-restore snapshots to keep as a rollback buffer. Pre-restores
# are NOT archival backups — they're rollback points for the synchronous
# restore path. They get their own relevance-based pool (this buffer + the
# snapshot tied to the current state + named ones) instead of competing for
# the manual/cron Sunday/recent archival slots: a pre-restore's created_at is
# the restore moment, which could fall on a Sunday and pollute the long-term
# weekly history with throwaway pre-restore state.
_PRE_RESTORE_RETENTION_COUNT = 3

# Serializes every write path (create + upload) so concurrent manual + cron +
# re-upload requests can't race on disk-space checks, `.partial` filenames, or
# the dedupe lookup. Single-process assumption — scale horizontally and this
# needs a file lock.
_BACKUP_WRITE_LOCK = asyncio.Lock()

# Separator used on the manual-source filename so a manual backup labeled
# "cron" (unlikely but possible) produces "phsar-<ts>-manual-cron.dump"
# instead of "phsar-<ts>-cron.dump" — prevents _guess_source_from_name from
# misclassifying a label-only collision when the sidecar meta is missing.
_SOURCE_FILENAME_SUFFIX: dict[BackupSource, str] = {
    BackupSource.manual: "-manual",
    BackupSource.cron: "-cron",
    BackupSource.pre_restore: "-pre-restore",
    BackupSource.upload: "-upload",
}


def _backup_dir() -> Path:
    path = Path(settings.BACKUP_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _meta_path(dump_path: Path) -> Path:
    return dump_path.parent / f"{dump_path.name}.meta.json"


def _pg_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PGPASSWORD"] = settings.DB_PASSWORD
    return env


def _pg_connection_args() -> list[str]:
    return [
        "-h", settings.DB_HOST,
        "-p", str(settings.DB_PORT),
        "-U", settings.DB_USER,
        "-d", settings.DB_NAME,
    ]


def _now_utc() -> datetime:
    return datetime.now(UTC)


def _timestamp_string() -> str:
    return _now_utc().strftime("%Y%m%d-%H%M%S")


def _sanitize_label(label: str | None) -> str | None:
    if not label:
        return None
    cleaned = _LABEL_SANITIZE_PATTERN.sub("-", label.strip().lower()).strip("-")
    return cleaned[:40] or None


def _build_filename(source: BackupSource, label: str | None) -> str:
    suffix = _SOURCE_FILENAME_SUFFIX[source]
    safe_label = _sanitize_label(label)
    if safe_label:
        suffix = f"{suffix}-{safe_label}"
    return f"phsar-{_timestamp_string()}{suffix}.dump"


def _guess_source_from_name(filename: str) -> BackupSource:
    # Order matters: if meta sidecar is missing for a manual backup whose
    # label happened to match another source token (e.g. "cron"), the
    # "-manual" segment wins over the later "-cron" substring.
    if "-manual" in filename:
        return BackupSource.manual
    if "-pre-restore" in filename:
        return BackupSource.pre_restore
    if "-cron" in filename:
        return BackupSource.cron
    if "-upload" in filename:
        return BackupSource.upload
    return BackupSource.manual


def get_backup_path(filename: str) -> Path:
    """Resolve a dump filename to its absolute path, raising BackupNotFoundError
    if the name doesn't match the safe pattern or the file doesn't exist. The
    single chokepoint every user-supplied filename (delete / restore / rename /
    reverify) flows through.

    `_FILENAME_PATTERN` is the path-traversal guard: it permits no path
    separators and no `..`, so the constructed path can never escape the backup
    dir. CodeQL flags the downstream sidecar file ops as `py/path-injection`
    because it doesn't model the regex as a sanitizer — those are dismissed as
    false positives (a resolve()/is_relative_to() containment check was tried
    and rejected: CodeQL doesn't credit it either, and it only adds noise)."""
    if not _FILENAME_PATTERN.match(filename):
        raise BackupNotFoundError(filename)
    path = _backup_dir() / filename
    if not path.is_file():
        raise BackupNotFoundError(filename)
    return path


def check_disk_space(required_bytes: int = _DISK_SPACE_REQUIRED_BYTES) -> None:
    usage = shutil.disk_usage(_backup_dir())
    if usage.free < required_bytes:
        raise BackupDiskSpaceError(usage.free, required_bytes)


def _current_db_path() -> Path:
    return _backup_dir() / _CURRENT_DB_FILENAME


def _read_current_db_filename() -> str | None:
    path = _current_db_path()
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text()).get("filename")
    except Exception:
        return None


def _mark_current_db_restored(filename: str) -> None:
    now = _now_utc().isoformat()
    _current_db_path().write_text(json.dumps({
        "filename": filename, "confirmed_at": now, "restored_at": now,
    }))


def _mark_current_db_confirmed(filename: str) -> None:
    _current_db_path().write_text(json.dumps({
        "filename": filename, "confirmed_at": _now_utc().isoformat(),
    }))




async def _compute_content_hash(dump_path: Path) -> tuple[str, str | None]:
    """Hash the logical content of a pg_dump custom-format archive, and pick the
    Alembic revision out of the same stream. Returns `(hash, revision)`.

    `pg_dump -Fc` output is not deterministic across runs of the same DB:
    the archive header embeds a creation timestamp, pg version strings, etc.
    We shell out to `pg_restore -f -` to stream the dump as plain SQL, strip
    the handful of lines that carry per-run values, and hash the remainder.
    Two dumps of a DB identical apart from the job log produce the same hash.

    The revision rides along here rather than in its own subprocess because this
    pass already streams every line of the archive, so it costs nothing — and
    reading it from the DUMP rather than the live DB is what makes it correct for
    an uploaded dump, whose schema is not the running one. `None` when the block
    isn't found, which the caller treats as "unknown", never as "stale".

    Also stands in for an explicit integrity check: a corrupt archive makes
    `pg_restore -f - ` exit non-zero, which this raises as BackupIntegrityError.
    """
    timeout = settings.BACKUP_RESTORE_TIMEOUT_SECONDS
    proc = await asyncio.create_subprocess_exec(
        "pg_restore", "-f", "-", str(dump_path),
        env=_pg_env(),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert proc.stdout is not None and proc.stderr is not None

    async def _hash_stdout() -> tuple[str, str | None]:
        hasher = hashlib.sha256()
        buffer = b""
        revision: str | None = None
        # The COPY block is `COPY public.alembic_version (version_num) FROM stdin;`
        # then the single revision row then `\.`, so the revision is simply the line
        # after the header. A flag rather than a lookbehind because the stream is
        # consumed line-by-line and only once.
        expect_revision = False
        # The block comes early in the data, so its header compare stops once it has passed.
        # Keyed on "have we seen the block", NOT on `revision is None` — a value
        # rejected by _REVISION_PATTERN sets that back to None and would rescan.
        revision_seen = False
        # The job log is bookkeeping, not content, so its rows and its id counter stay
        # out of the hash: by the next dump the previous backup's own row has turned
        # `succeeded`, and every job enqueued in between has moved the counter, so no
        # two backups the worker runs would ever match. The cost: on a match the older
        # dump stays Current with its older job log, so a restore of it, or a pre-restore
        # rollback, loses the job rows since.
        job_log_copy = f"COPY public.{_JOBS_DUMP_STAGING_TABLE} ".encode()
        job_counter = b"SELECT pg_catalog.setval('public.jobs_id_seq', "
        in_job_log = False
        assert proc.stdout is not None  # created with stdout=PIPE
        while chunk := await proc.stdout.read(1024 * 1024):
            buffer += chunk
            lines = buffer.split(b"\n")
            buffer = lines.pop()
            for line in lines:
                if in_job_log:
                    in_job_log = line != b"\\."
                    continue
                if line.startswith(job_log_copy):
                    in_job_log = True
                    continue
                if line.startswith(job_counter):
                    continue
                if expect_revision:
                    expect_revision = False
                    candidate = line.decode(errors="replace").strip()
                    revision = candidate if _REVISION_PATTERN.match(candidate) else None
                elif not revision_seen and line.startswith(b"COPY public.alembic_version "):
                    expect_revision = True
                    revision_seen = True
                if not _VARIABLE_LINE_RE.match(line):
                    hasher.update(line)
                    hasher.update(b"\n")
        if buffer and not _VARIABLE_LINE_RE.match(buffer):
            hasher.update(buffer)
        return hasher.hexdigest(), revision

    try:
        # Drain stdout + stderr concurrently: pg_restore can emit enough
        # warnings to fill the ~64 KB pipe buffer, at which point it would
        # block on stderr while we're still reading stdout → deadlock.
        async with asyncio.timeout(timeout):
            (digest, revision), stderr_bytes = await asyncio.gather(
                _hash_stdout(), proc.stderr.read(),
            )
    except BaseException as exc:
        await kill_and_reap(proc)
        if isinstance(exc, TimeoutError):
            raise BackupIntegrityError(
                dump_path.name,
                f"pg_restore -f - exceeded the {timeout // 60}-minute timeout",
            ) from None
        raise
    await proc.wait()
    if proc.returncode != 0:
        raise BackupIntegrityError(
            dump_path.name,
            "pg_restore -f - failed: "
            + stderr_bytes.decode(errors="replace").strip()[:300],
        )
    return digest, revision


async def _find_duplicate(content_hash: str) -> BackupMetadata | None:
    for existing in await list_backups():
        if existing.content_hash == content_hash:
            return existing
    return None


async def _check_integrity(dump_path: Path) -> BackupIntegrity:
    returncode, _, _ = await run_capture(
        ["pg_restore", "--list", str(dump_path)],
        env=_pg_env(),
        capture_stdout=False,
    )
    return BackupIntegrity.ok if returncode == 0 else BackupIntegrity.corrupt


def _write_meta(dump_path: Path, meta: BackupMetadata) -> None:
    _meta_path(dump_path).write_text(meta.model_dump_json())


def _read_meta(dump_path: Path) -> BackupMetadata | None:
    meta_file = _meta_path(dump_path)
    if not meta_file.is_file():
        return None
    try:
        return BackupMetadata.model_validate_json(meta_file.read_text())
    except Exception:
        return None


def _stamp_revision(filename: str, revision: str) -> None:
    """Write `alembic_revision` onto an existing sidecar, in place.

    Not `_set_meta_field`: its caller already holds `_BACKUP_WRITE_LOCK` and
    `asyncio.Lock` isn't reentrant. Re-reads the RAW sidecar because the caller's copy
    came from a listing and carries derived fields that must not persist.
    """
    dump_path = get_backup_path(filename)
    raw = _read_meta(dump_path)
    if raw is None:
        return  # Deleted mid-job; the next listing rebuilds it.
    _write_meta(dump_path, raw.model_copy(update={"alembic_revision": revision}))


async def _set_meta_field(filename: str, **updates: object) -> BackupMetadata:
    """Read a dump's sidecar (rebuilding it if absent), apply field updates,
    and rewrite it. Shared by rename (`name`) and the restore-link stamp
    (`restored_to`). Returns the updated metadata with is_current re-stamped
    against the live pointer."""
    dump_path = get_backup_path(filename)
    # Honor the module's all-writes-serialized invariant so a rename can't
    # interleave its read-modify-write with another sidecar write.
    async with _BACKUP_WRITE_LOCK:
        meta = _read_meta(dump_path)
        if meta is None:
            meta = await _rebuild_meta(dump_path)
        meta = meta.model_copy(update=updates)
        _write_meta(dump_path, meta)
    if _read_current_db_filename() == filename:
        meta = meta.model_copy(update={"is_current": True})
    return meta


async def _rebuild_meta(dump_path: Path) -> BackupMetadata:
    integrity = await _check_integrity(dump_path)
    meta = BackupMetadata(
        filename=dump_path.name,
        size_bytes=dump_path.stat().st_size,
        created_at=datetime.fromtimestamp(dump_path.stat().st_mtime, tz=UTC),
        integrity=integrity,
        source=_guess_source_from_name(dump_path.name),
    )
    _write_meta(dump_path, meta)
    return meta


async def _finalize_partial_dump(
    partial_path: Path,
    final_path: Path,
    source: BackupSource,
) -> tuple[BackupMetadata, bool]:
    """Shared tail for create + upload: hash → dedupe check → rename → write
    sidecar. Returns `(metadata, was_duplicate)` — callers decide whether a
    dedupe hit is an error (manual creates + uploads raise) or a silent
    return (cron + pre-restore), AND whether to move the Current pointer
    (live-capturing creates do, uploads don't). The caller removes
    `partial_path` however this ends; a unique dump has been renamed away."""
    content_hash, alembic_revision = await _compute_content_hash(partial_path)

    duplicate = await _find_duplicate(content_hash)
    if duplicate is not None:
        # Matching content ⇒ the revision just parsed is this dump's too, so
        # stamp a sidecar that lacks one. The ONLY path that can stamp an existing
        # dump (`_rebuild_meta` is TOC-only), and what lets the self-heal converge
        # instead of re-dumping and discarding the revision every boot.
        if duplicate.alembic_revision is None and alembic_revision is not None:
            _stamp_revision(duplicate.filename, alembic_revision)
            duplicate = duplicate.model_copy(
                update={"alembic_revision": alembic_revision},
            )
        return duplicate, True

    partial_path.rename(final_path)

    metadata = BackupMetadata(
        filename=final_path.name,
        size_bytes=final_path.stat().st_size,
        created_at=_now_utc(),
        integrity=BackupIntegrity.ok,
        source=source,
        content_hash=content_hash,
        alembic_revision=alembic_revision,
    )
    _write_meta(final_path, metadata)
    return metadata, False


# Name leads with an underscore so admins skimming `\dt` recognize it as
# a transient internal table, not part of the schema. Created and dropped
# inside `_BACKUP_WRITE_LOCK` so concurrent backups can't race the name.
_JOBS_DUMP_STAGING_TABLE = "_jobs_dump_staging"


async def _stage_jobs_for_dump() -> None:
    """Snapshot the terminal-state (succeeded/failed) `jobs` rows into a
    staging table that pg_dump will include in place of the live `jobs`
    table. Running/queued rows are intentionally excluded — the dump is
    a point-in-time MVCC snapshot, so in-flight rows would resurrect as
    zombies after restore (no in-process worker driving them).
    """
    async with async_session_maker() as session:
        await session.execute(text(f"DROP TABLE IF EXISTS {_JOBS_DUMP_STAGING_TABLE}"))
        await session.execute(text(
            f"CREATE TABLE {_JOBS_DUMP_STAGING_TABLE} AS "
            "SELECT * FROM jobs WHERE status IN ('succeeded', 'failed')"
        ))
        await session.commit()


async def _drop_jobs_staging() -> None:
    """Best-effort drop. Always called in a finally so a pg_dump crash
    can't leave the staging table behind for the next run to trip over."""
    try:
        async with async_session_maker() as session:
            await session.execute(text(f"DROP TABLE IF EXISTS {_JOBS_DUMP_STAGING_TABLE}"))
            await session.commit()
    except Exception:
        logger.exception("Failed to drop jobs-dump staging table")


async def create_backup(
    source: BackupSource = BackupSource.manual,
    label: str | None = None,
) -> BackupMetadata:
    async with _BACKUP_WRITE_LOCK:
        check_disk_space()

        filename = _build_filename(source, label)
        backup_dir = _backup_dir()
        partial_path = backup_dir / f"{filename}.partial"
        final_path = backup_dir / filename

        await _stage_jobs_for_dump()
        try:
            returncode, _, stderr = await run_capture(
                [
                    "pg_dump",
                    *_pg_connection_args(),
                    "-Fc",
                    # Skip jobs ROW data; its terminal rows ride in via
                    # `_jobs_dump_staging` (created above). The table
                    # schema is intentionally retained — without DDL in
                    # the dump, pg_restore --clean would fail to drop
                    # `users` because jobs.requested_by_user_id keeps a
                    # live FK on users(id). With --exclude-table-data the
                    # jobs table is dropped + recreated empty at restore
                    # time, the merge below repopulates the audit rows,
                    # and the live in-flight rows (if any) disappear
                    # alongside the rest of the rolled-back state. Its id
                    # counter stays in, though the content hash skips it: a
                    # restore runs its merge last, and until then the dumped
                    # counter keeps a job enqueued meanwhile (a cron call the
                    # maintenance gate allowlists) above the ids it inserts.
                    "--exclude-table-data=jobs",
                    # Derived per user and ~1 MB each: docs/features/recommender.md, "Serving".
                    "--exclude-table-data=recommendation_resume",
                    "-f", str(partial_path),
                ],
                env=_pg_env(),
            )
            if returncode != 0:
                raise BackupIntegrityError(filename, stderr.decode(errors="replace").strip()[:500])
            metadata, was_duplicate = await _finalize_partial_dump(
                partial_path, final_path, source,
            )
        finally:
            partial_path.unlink(missing_ok=True)
            await _drop_jobs_staging()
        # pg_dump just captured live state, so the resulting `metadata.filename`
        # IS the dump that matches live — whether it's a new unique dump or a
        # dedupe hit pointing at an existing one. Move Current to it.
        _mark_current_db_confirmed(metadata.filename)
        metadata = metadata.model_copy(update={"is_current": True})
        # Manual surfaces dedupe as a 409 so the admin sees a clear "identical
        # to X" error; cron / pre-restore silently return the matched dump so
        # unchanged DBs don't accumulate no-op snapshots.
        if was_duplicate and source == BackupSource.manual:
            raise DuplicateBackupError(metadata)
        return metadata


async def reverify_backups() -> dict[str, int]:
    """Re-run the cheap `pg_restore --list` integrity check on every dump and
    refresh the sidecar `integrity` when it changed.

    The create-time `integrity` flag is a point-in-time snapshot — without
    this, a dump that corrupts on disk after creation (truncation, bad
    sector, partial copy) keeps listing as `ok` forever, and retention trusts
    that flag for its `most recent known-good` pin. Cheap to run nightly:
    `--list` reads only the archive TOC, not the data, so it's sub-second per
    dump regardless of dump size (the full-decompress check, `pg_restore
    -f -`, stays reserved for create-time content hashing). Run BEFORE
    retention so the known-good pin reflects current disk state.
    """
    backup_dir = _backup_dir()
    checked = 0
    newly_corrupt = 0
    for meta in await list_backups():
        dump_path = backup_dir / meta.filename
        # Backup jobs don't bracket maintenance, so an admin delete can race
        # this loop. A vanished dump would otherwise read as `corrupt` and then
        # raise BackupNotFoundError on the sidecar rewrite, failing the whole
        # job — skip it instead of treating a deletion as corruption.
        if not dump_path.is_file():
            continue
        integrity = await _check_integrity(dump_path)
        checked += 1
        if integrity != meta.integrity:
            try:
                await _set_meta_field(meta.filename, integrity=integrity)
            except BackupNotFoundError:
                continue  # deleted between the is_file check and the rewrite
            if integrity == BackupIntegrity.corrupt:
                newly_corrupt += 1
                logger.warning(
                    "Backup %s failed re-verification — integrity %s -> corrupt",
                    meta.filename, meta.integrity.value,
                )
    return {"checked": checked, "newly_corrupt": newly_corrupt}


async def enqueue_backup_job(
    db: AsyncSession,
    source: BackupSource,
    label: str | None,
    requested_by_user_id: int | None,
) -> JobEnqueuedResponse:
    """The single enqueue path for every backup trigger: the manual endpoint, the
    cron endpoints, and the startup self-heal.

    Backup work flows through the JobWorker so admins don't wait minutes for
    pg_dump and the cron path gets FIFO sequencing + crash recovery for free. The
    dispatcher (`backup_dispatcher`) applies retention after every job — manual and
    cron share the same 14-recent + 8-Sunday + 1-known-good pool, so a manual-only
    install doesn't accumulate dumps indefinitely.

    Manual backups attribute to the admin user so the row surfaces in *their* bell
    only — multi-admin deployments don't get cross-admin bell clutter. Cron and the
    self-heal leave `requested_by_user_id=None` (system job, same pattern as
    sweeps), invisible to every user's bell — the dump list is their audit log.
    """
    payload: dict[str, Any] = {"source": source.value}
    if label:
        payload["label"] = label
    job = make_job(
        JobKind.backup,
        status=JobStatus.queued,
        requested_by_user_id=requested_by_user_id,
        payload=payload,
    )
    db.add(job)
    await db.commit()
    job_worker.notify()
    return JobEnqueuedResponse(job_uuid=job.uuid)


async def ensure_up_to_date_backup() -> None:
    """Enqueue a backup when no dump on disk is restorable against the live schema.

    `docker/entrypoint.sh` runs `alembic upgrade head` BEFORE the app process starts,
    so after a deploy that migrated, every existing dump carries the previous
    revision and restoring one would roll the schema back under the running code.
    That is the window this closes: without it a migration leaves the install with no
    restorable backup until the next nightly cron.

    Reads the server-derived `status`, so the card and this decision can't disagree.
    """
    listing = await list_backups_with_revision()
    if listing.db_revision is None:
        # Can't tell → don't act. `status` is a comparison against this value, so a
        # dump taken now couldn't clear the condition either — it would re-fire every
        # restart and evict real history from the archival pool.
        logger.warning(
            "Live Alembic revision unreadable — skipping the backup self-heal "
            "rather than dumping on a verdict that can't be computed",
        )
        return
    if any(b.status is BackupStatus.ok for b in listing.backups):
        return
    async with async_session_maker() as session:
        # A restart landing while a dump is still queued/running must not stack a
        # second one — the listing above can't see an in-flight job.
        if await JobDAO().count_active_by_kind(session, JobKind.backup):
            logger.info("No restorable backup, but one is already in flight — skipping")
            return
        enqueued = await enqueue_backup_job(
            session, BackupSource.cron, label=None, requested_by_user_id=None,
        )
        logger.warning(
            "No backup is restorable against schema %s — enqueued %s. On disk: %s",
            listing.db_revision,
            enqueued.job_uuid,
            # Set, not a genexp: an install with 20 dumps on one revision should
            # log that revision once.
            sorted({
                f"{b.alembic_revision or 'unknown'}:{b.status.value}"
                for b in listing.backups
            }),
        )


async def read_db_revision() -> str | None:
    """The live DB's Alembic revision, or None if it can't be read.

    Compared against each dump's stored `alembic_revision` to decide whether
    restoring it would roll the schema back. Failing soft is deliberate: an
    unreadable revision must degrade the whole list to "schema unknown", never
    break the listing or accuse every dump of being stale.
    """
    try:
        async with async_session_maker() as session:
            result = await session.execute(text("SELECT version_num FROM alembic_version"))
            return result.scalars().first()
    except Exception:
        logger.exception("Could not read the live Alembic revision")
        return None


def _backup_status(
    integrity: BackupIntegrity, schema_current: bool | None,
) -> BackupStatus:
    """Compose the two verdicts into one. A corrupt file outranks any schema
    finding (what schema it claims is beside the point if it won't restore), and a
    dump whose revision couldn't be compared is `unknown` rather than `ok` — see
    BackupStatus for why that distinction is load-bearing."""
    if integrity is BackupIntegrity.corrupt:
        return BackupStatus.corrupt
    if schema_current is False:
        return BackupStatus.outdated
    if integrity is BackupIntegrity.ok and schema_current is True:
        return BackupStatus.ok
    return BackupStatus.unknown


async def list_backups() -> list[BackupMetadata]:
    """The dumps as recorded on disk, with `status`/`schema_current` left at their
    defaults. For the callers that only read persisted fields — dedupe, retention,
    reverify — so they don't pay a `read_db_revision()` round-trip per listing."""
    return await _list_dumps()


async def list_backups_with_revision() -> BackupListResponse:
    """Every dump plus the live revision its `status` was judged against.

    ONE `read_db_revision()` for the whole response: read it again per row, or again
    for the envelope, and a migration landing between two reads can badge a row
    "outdated against X" beside a displayed live revision that isn't X — the
    two-consumers-one-question divergence `status` exists to remove.
    """
    db_revision = await read_db_revision()
    items = [
        _with_schema_verdict(meta, db_revision)
        for meta in await _list_dumps()
    ]
    return BackupListResponse(db_revision=db_revision, backups=items)


def _with_schema_verdict(
    meta: BackupMetadata, db_revision: str | None,
) -> BackupMetadata:
    """Stamp the two derived schema fields. Both-known → a real verdict; either side
    missing → `None`, which the UI renders differently from a mismatch."""
    schema_current = (
        meta.alembic_revision == db_revision
        if db_revision is not None and meta.alembic_revision is not None
        else None
    )
    return meta.model_copy(update={
        "schema_current": schema_current,
        "status": _backup_status(meta.integrity, schema_current),
    })


async def _list_dumps() -> list[BackupMetadata]:
    """Glob the backup dir into sidecar-backed metadata, newest first, with
    `is_current` + `previous_state` derived from the pointer."""
    backup_dir = _backup_dir()
    current_filename = _read_current_db_filename()
    items: list[BackupMetadata] = []
    for path in backup_dir.glob("phsar-*.dump"):
        if not _FILENAME_PATTERN.match(path.name):
            continue
        meta = _read_meta(path)
        if meta is None:
            meta = await _rebuild_meta(path)
        else:
            actual_size = path.stat().st_size
            if meta.size_bytes != actual_size:
                meta = meta.model_copy(update={"size_bytes": actual_size})
        if current_filename and path.name == current_filename:
            meta = meta.model_copy(update={"is_current": True})
        items.append(meta)
    items.sort(key=lambda m: m.created_at, reverse=True)

    # Stamp the current row with the pre-restore snapshot it superseded (the
    # "state before the current restore"), if the current state came from a
    # restore. Derived here like is_current rather than persisted.
    if current_filename:
        # `m.filename != current_filename` guards the self-reference case:
        # restoring a dump whose content already equals the live DB dedupes the
        # pre-restore snapshot to the restore target itself, so its sidecar
        # carries `restored_to == own filename`. Without this guard the current
        # row would advertise itself as its own "previous state".
        prior = next(
            (
                m for m in items
                if m.restored_to == current_filename
                and m.filename != current_filename
            ),
            None,
        )
        if prior is not None:
            for i, m in enumerate(items):
                if m.filename == current_filename:
                    items[i] = m.model_copy(
                        update={"previous_state": prior.filename}
                    )
                    break
    return items


async def delete_backup(filename: str) -> None:
    path = get_backup_path(filename)
    path.unlink(missing_ok=True)
    _meta_path(path).unlink(missing_ok=True)
    if _read_current_db_filename() == filename:
        _current_db_path().unlink(missing_ok=True)


async def set_backup_name(filename: str, name: str | None) -> BackupMetadata:
    """Set (or clear) a dump's admin display name. A non-empty name pins the
    dump against auto-retention; a blank/None name clears the pin. The name is
    trimmed and never touches the filename (unlike the creation-time label)."""
    return await _set_meta_field(filename, name=(name or "").strip() or None)


# The post-restore vectors-and-map pass outlives the request that started it; the event
# loop keeps only a weak reference to a task.
_post_restore_tasks: set[asyncio.Task] = set()


async def _sync_vectors_and_map() -> None:
    try:
        async with async_session_maker() as session:
            await sync_vectors_and_map(session)
    except Exception:
        logger.exception("Post-restore re-embed or galaxy map check failed")


async def restore_backup(
    filename: str,
    confirm: str,
    caller_username: str,
    caller_user_id: int,
) -> BackupMetadata:
    if confirm != caller_username:
        raise ConfirmationMismatchError()

    target_path = get_backup_path(filename)

    # Take the pre-restore snapshot BEFORE flipping the maintenance flag.
    # pg_dump is non-destructive and runs via subprocess (not through our
    # middleware), so there's no reason to block every user for the dump.
    pre_snapshot = await create_backup(source=BackupSource.pre_restore)

    set_maintenance(True)
    count_restore()
    restore_error: str | None = None
    try:
        # pg_restore --clean needs ACCESS EXCLUSIVE locks to DROP tables.
        # Anything else holding even ACCESS SHARE makes it hang.
        # Close our own pool first, then kick off any stragglers (psql shells,
        # notebook sessions, etc.) before running the restore.
        await engine.dispose()
        # Double terminate with a short sleep: requests that slipped past the
        # maintenance gate before it flipped may still be acquiring fresh
        # connections here; the second pass catches those stragglers before
        # pg_restore hits DROP and hangs on their ACCESS SHARE locks.
        await _terminate_other_sessions()
        await asyncio.sleep(0.1)
        await _terminate_other_sessions()

        await _run_pg_restore(target_path, filename)
        _mark_current_db_restored(filename)
        # Link the pre-restore snapshot to the dump it preceded so the UI
        # can show "state before the current restore" and retention can
        # pin the snapshot tied to the now-current state.
        #
        # Dedup edge case: create_backup(pre_restore) dedupes silently, so
        # when the live DB already matched an existing dump (often a
        # manual/cron one) `pre_snapshot.filename` is THAT dump, and we
        # stamp restored_to onto its sidecar. That's intentional and
        # correct — the matched dump genuinely is the pre-restore state and
        # is already retained — but two consequences follow: (1) a
        # manual/cron sidecar can carry restored_to (only previous_state
        # derivation reads it; harmless), and (2) it's pinned by its own
        # archival rules, NOT the pre-restore pool's restored_to pin, so if
        # it ages out of the archival window the "Previous state" link
        # dangles. Acceptable; see services/CLAUDE.md.
        try:
            # Reassign so the returned metadata reflects the post-restore
            # pointer (is_current re-stamped) and the restored_to link,
            # instead of the stale snapshot captured at pre-restore create.
            pre_snapshot = await _set_meta_field(
                pre_snapshot.filename, restored_to=filename
            )
        except Exception:
            logger.warning(
                "Failed to stamp restored_to on pre-restore snapshot %s",
                pre_snapshot.filename, exc_info=True,
            )
    except BaseException as exc:
        # Captured for the audit row in `finally`; re-raised so HTTP still 5xx's.
        # BaseException so a cancelled restore records a failure too, not a
        # success; a cancellation carries no message of its own.
        restore_error = (
            "Restore cancelled" if isinstance(exc, asyncio.CancelledError) else str(exc)
        )
        raise
    finally:
        try:
            # A pg_restore that failed, timed out or was cancelled may leave its
            # server session running inside a statement that never reads from the
            # killed client (an index build), holding every lock the restore took.
            # Terminating it lets the rollback finish before the gate lifts.
            if restore_error is not None:
                await _terminate_other_sessions()

            # Prime the pool BEFORE lifting the maintenance gate so user requests
            # don't race the first post-restore connect (which would otherwise
            # flap Coolify's liveness probe). Bounded with wait_for so a broken
            # post-restore DB can't hang the finally block; if warm-up fails the
            # gate lifts anyway and the next request will surface the real error.
            try:
                async with engine.connect() as conn:
                    await asyncio.wait_for(conn.execute(text("SELECT 1")), timeout=5.0)
            except Exception:
                logger.warning("Post-restore engine warm-up failed", exc_info=True)

            # Merge the restored audit rows back into the live `jobs` table and
            # append the restore Job row itself. `restore_error` is None on
            # success → status=succeeded; non-None on pg_restore failure →
            # status=failed with the original message preserved. Wrapped in
            # try/except + wait_for so the audit step can't deadlock the
            # maintenance gate — at worst the admin loses one operational log
            # line. The wait_for bound protects against a broken post-restore DB
            # where `async_session_maker()` hangs on connection acquisition.
            try:
                await asyncio.wait_for(
                    _merge_jobs_audit_and_record_restore(
                        filename=filename,
                        pre_snapshot_filename=pre_snapshot.filename,
                        caller_username=caller_username,
                        caller_user_id=caller_user_id,
                        error=restore_error,
                    ),
                    timeout=30.0,
                )
            except Exception:
                logger.exception("Post-restore jobs-audit merge / restore-row insert failed")

            # Re-seed browse (docs/features/browse.md, Definitions are seeded) before the gate
            # lifts, so no request sees the dump's set.
            if restore_error is None:
                try:
                    async with async_session_maker() as session:
                        await asyncio.wait_for(seed_browse(session), timeout=30.0)
                        await session.commit()
                except Exception:
                    logger.exception("Post-restore browse re-seed failed")
        finally:
            # Lifted whatever the steps above raised, a second cancellation included:
            # each catches its own errors, but one that escapes would otherwise leave
            # every request 503'ing until a restart. A logger handler failing inside
            # set_maintenance would do the same, so it is caught too.
            try:
                set_maintenance(False)
            except Exception:
                logger.exception("set_maintenance(False) failed in restore finally")

    # Outside the gate: a re-embed runs for minutes.
    task = asyncio.create_task(_sync_vectors_and_map())
    _post_restore_tasks.add(task)
    task.add_done_callback(_post_restore_tasks.discard)
    return pre_snapshot


async def _merge_jobs_audit_and_record_restore(
    *,
    filename: str,
    pre_snapshot_filename: str,
    caller_username: str,
    caller_user_id: int,
    error: str | None,
) -> None:
    """Merge the staged audit rows into the live `jobs` table (only on a
    successful pg_restore — a failed one rolled back, so the live `jobs` rows
    are intact and the dump's staging table never arrived), then append a
    single Job row recording this restore itself.

    `caller_username` is denormed into the payload so deleting the admin
    user later doesn't erase the audit string. `error` carries the
    pg_restore failure message through to `error_message`.
    """
    async with async_session_maker() as session:
        if error is None:
            staging_exists = await session.scalar(text(
                "SELECT EXISTS ("
                "  SELECT 1 FROM information_schema.tables "
                "  WHERE table_schema = current_schema() "
                f"  AND table_name = '{_JOBS_DUMP_STAGING_TABLE}'"
                ")"
            ))
            if staging_exists:
                await session.execute(text(
                    f"INSERT INTO jobs SELECT * FROM {_JOBS_DUMP_STAGING_TABLE} "
                    "ON CONFLICT (id) DO NOTHING"
                ))
                await session.execute(text(f"DROP TABLE {_JOBS_DUMP_STAGING_TABLE}"))
                # Advance jobs_id_seq past max(id) so the next INSERT
                # (the restore_job below + every subsequent job creation)
                # can't collide with rows we just merged in. The restored
                # sequence value reflects whatever was next at dump time,
                # which may be ≤ staging's max id if the live DB issued
                # ids after the dump was taken.
                await session.execute(text(
                    "SELECT setval('jobs_id_seq', "
                    "GREATEST(COALESCE((SELECT MAX(id) FROM jobs), 0), 1))"
                ))

        now = datetime.now(UTC)
        status = JobStatus.failed if error is not None else JobStatus.succeeded
        restore_job = make_job(
            JobKind.restore,
            status=status,
            requested_by_user_id=caller_user_id,
            payload={
                "filename": filename,
                "pre_snapshot_filename": pre_snapshot_filename,
                "caller_username": caller_username,
            },
            result_summary={
                "restored_from": filename,
                "pre_restore_snapshot": pre_snapshot_filename,
            },
            error_message=error,
            started_at=now,
            finished_at=now,
        )
        session.add(restore_job)
        await session.commit()


async def _run_pg_restore(target_path: Path, filename: str) -> None:
    """Spawn pg_restore against the live DB, streaming into --clean --if-exists
    (drops + recreates every object). Caller owns the maintenance flag and
    pool-disposal lifecycle.

    `--single-transaction` is what makes a restore all or nothing
    (docs/features/backups.md, "Restore"): the drops are transactional DDL, and
    it stops at the first error, where pg_restore would otherwise carry on into
    a mixed state.
    """
    timeout = settings.BACKUP_RESTORE_TIMEOUT_SECONDS
    try:
        async with asyncio.timeout(timeout):
            returncode, _, stderr = await run_capture(
                [
                    "pg_restore",
                    *_pg_connection_args(),
                    "--clean",
                    "--if-exists",
                    "--no-owner",
                    "--no-privileges",
                    "--single-transaction",
                    str(target_path),
                ],
                env=_pg_env(),
            )
    except TimeoutError:
        raise BackupRestoreError(
            filename,
            f"pg_restore exceeded the {timeout // 60}-minute timeout and was "
            "stopped, so it rolled back and the database is unchanged. Raise "
            "BACKUP_RESTORE_TIMEOUT_SECONDS if the dump is larger than "
            "previously seen.",
        ) from None

    if returncode != 0:
        raise BackupRestoreError(
            filename,
            "pg_restore stopped at an error, so it rolled back and the database "
            "is unchanged: " + stderr.decode(errors="replace").strip()[:500],
        )


async def _terminate_other_sessions() -> None:
    # Fire-and-forget: if psql fails we still try pg_restore. Better to hit the
    # real lock-wait error message than mask it behind a terminate failure. We
    # log stderr at WARNING so a missing psql binary or auth failure leaves a
    # breadcrumb for the "pg_restore hung on locks" postmortem.
    #
    # The timeout argument makes each terminate wait until that backend has
    # exited (up to 5 s), so its locks are released when this returns, not
    # merely requested. The whole call is bounded too: it runs with the
    # maintenance gate up, and a stalled psql must not hold it there.
    timeout = 30
    try:
        async with asyncio.timeout(timeout):
            returncode, _, stderr = await run_capture(
                [
                    "psql",
                    *_pg_connection_args(),
                    "-c",
                    "SELECT pg_terminate_backend(pid, 5000) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND pid <> pg_backend_pid();",
                ],
                env=_pg_env(),
                capture_stdout=False,
            )
    except TimeoutError:
        logger.warning("Terminate-other-sessions psql exceeded %ss", timeout)
        return
    except Exception:
        logger.warning("Terminate-other-sessions psql failed to run", exc_info=True)
        return
    if returncode != 0 and stderr:
        logger.warning(
            "Terminate-other-sessions psql returned %s: %s",
            returncode,
            stderr.decode(errors="replace").strip()[:300],
        )


def _is_sunday_utc(dt: datetime) -> bool:
    return dt.weekday() == 6


def _latest_per_sunday(candidates: list[BackupMetadata], weeks: int) -> list[BackupMetadata]:
    """Return the latest dump on each of the most recent `weeks` distinct
    Sundays. `candidates` is newest-first (as `list_backups` returns), so the
    first dump seen for a given Sunday date IS that Sunday's latest — that's
    what we keep. Fixes the prior `[... ][:8]` slice, which kept the 8 most
    recent Sunday-*created* dumps and let several dumps from one busy Sunday
    consume every slot."""
    latest_by_date: dict[str, BackupMetadata] = {}
    for b in candidates:
        if not _is_sunday_utc(b.created_at):
            continue
        day = b.created_at.date().isoformat()  # serializable key, one per Sunday
        if day not in latest_by_date:  # first seen == latest (newest-first)
            latest_by_date[day] = b
    by_recency = sorted(
        latest_by_date.values(), key=lambda b: b.created_at, reverse=True,
    )
    return by_recency[:weeks]


async def apply_retention() -> list[str]:
    """Evict old backups. Three independent pools:

    - Archival (manual + cron): 14 most recent + the latest dump on each of
      the last 8 distinct Sundays + the most recent known-good dump,
      regardless of age.
    - Pre-restore: relevance-based, NOT archival. Pre-restores are rollback
      points, not weekly history, so they never compete for the Sunday/recent
      slots above. Keep the one tied to the current state, plus the
      `_PRE_RESTORE_RETENTION_COUNT` most recent as an "undo the undo" buffer;
      discard older ones once they're no longer relevant.
    - Uploads: the `_UPLOAD_RETENTION_COUNT` most recent.

    Every pool pins the `is_current` dump (matches the live DB) and any
    named dump (the admin actively chose to keep it) regardless of age. Named
    dumps are kept ON TOP of a full rolling window — they're filtered out
    before the recent/Sunday/cap slots are counted, so pinning a backup never
    starves the auto-managed window (else 14 pinned dumps would evict every
    fresh nightly backup).
    """
    backups = await list_backups()
    current_filename = _read_current_db_filename()
    deleted: list[str] = []

    def _auto(pool: list[BackupMetadata]) -> list[BackupMetadata]:
        # Slots are counted over auto-managed (un-pinned) dumps only; named
        # dumps are always kept via the pin below and must not consume slots.
        return [b for b in pool if not b.name]

    def _evict(pool: list[BackupMetadata], keep: set[str]) -> None:
        for b in pool:
            # Age-independent pins: is_current (matches live DB — a stack of
            # dedupe-hit re-confirms could otherwise push an older-but-pointed
            # -at dump out of the recent window) and any named dump (the admin
            # actively chose to keep it).
            if b.is_current or b.name or b.filename in keep:
                continue
            deleted.append(b.filename)

    # --- archival pool (manual + cron) -----------------------------------
    archival = [
        b for b in backups
        if b.source in (BackupSource.cron, BackupSource.manual)
    ]
    auto_archival = _auto(archival)
    keep: set[str] = (
        {b.filename for b in auto_archival[:14]}
        | {b.filename for b in _latest_per_sunday(auto_archival, weeks=8)}
    )
    # Trusts the sidecar integrity flag. The backup dispatcher runs
    # reverify_backups() immediately before retention so this reflects
    # current disk state; a future retention-only caller must reverify first
    # or this pin can crown a since-corrupted dump as "known good".
    most_recent_ok = next(
        (b for b in archival if b.integrity == BackupIntegrity.ok), None,
    )
    if most_recent_ok is not None:
        keep.add(most_recent_ok.filename)
    _evict(archival, keep)

    # --- pre-restore pool ------------------------------------------------
    # Relevance-based: the snapshot tied to the current state is the active
    # rollback point and is always kept; a small recency buffer covers a
    # chain of recent restores. Everything older ages out.
    pre_restores = [b for b in backups if b.source == BackupSource.pre_restore]
    pre_keep = {b.filename for b in _auto(pre_restores)[:_PRE_RESTORE_RETENTION_COUNT]}
    if current_filename is not None:
        # Guard against None == None pinning every unlinked pre-restore on a
        # fresh install (no pointer yet, restored_to also None).
        pre_keep.update(
            b.filename for b in pre_restores if b.restored_to == current_filename
        )
    _evict(pre_restores, pre_keep)

    # --- upload pool -----------------------------------------------------
    # Cap uploaded dumps to avoid unbounded disk growth — a 2 GiB upload cap
    # with no eviction would let an admin (or a runaway script) fill the
    # volume.
    uploads = [b for b in backups if b.source == BackupSource.upload]
    upload_keep = {b.filename for b in _auto(uploads)[:_UPLOAD_RETENTION_COUNT]}
    _evict(uploads, upload_keep)

    for filename in deleted:
        await delete_backup(filename)

    return deleted


async def save_uploaded_backup(upload_file: UploadFile) -> BackupMetadata:
    async with _BACKUP_WRITE_LOCK:
        check_disk_space()

        original_stem = Path(upload_file.filename or "upload").stem
        filename = _build_filename(BackupSource.upload, original_stem)
        backup_dir = _backup_dir()
        partial_path = backup_dir / f"{filename}.partial"
        final_path = backup_dir / filename

        try:
            bytes_written = 0
            last_disk_check = 0
            with partial_path.open("wb") as f:
                while chunk := await upload_file.read(_UPLOAD_CHUNK_BYTES):
                    bytes_written += len(chunk)
                    if bytes_written > _UPLOAD_MAX_BYTES:
                        raise BackupUploadTooLargeError(bytes_written, _UPLOAD_MAX_BYTES)
                    f.write(chunk)
                    # Recheck free space periodically so a slow upload that
                    # fills the disk while streaming can't knock out the
                    # scheduled-backup / pre-restore-snapshot paths.
                    if bytes_written - last_disk_check >= _UPLOAD_FREE_CHECK_EVERY_BYTES:
                        check_disk_space()
                        last_disk_check = bytes_written
            metadata, was_duplicate = await _finalize_partial_dump(
                partial_path, final_path, BackupSource.upload,
            )
        finally:
            partial_path.unlink(missing_ok=True)
        # Uploads never move the Current pointer — bytes are external and we
        # can't verify they represent live DB state. Stamp is_current
        # truthfully against whatever the pointer holds right now: for a
        # dedupe hit the matched dump may already be Current, for a unique
        # upload the new filename can't equal the unchanged pointer.
        pointer = _read_current_db_filename()
        metadata = metadata.model_copy(update={"is_current": metadata.filename == pointer})
        if was_duplicate:
            raise DuplicateBackupError(metadata)
        return metadata
