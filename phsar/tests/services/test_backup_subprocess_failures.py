"""Failure-branch tests for backup_service that don't shell out to real
pg_dump / pg_restore / psql. They inject a fake subprocess runner via the
seam in app.services._pg_subprocess so we can exercise non-zero returncodes,
timeouts, and corrupt-archive stderr without an actual Postgres install."""

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import maintenance
from app.exceptions import BackupIntegrityError, BackupRestoreError
from app.schemas.backup_schema import BackupIntegrity, BackupSource
from app.services import _pg_subprocess, backup_service


class _FakeProcess:
    """Stand-in for asyncio.subprocess.Process. Supports the subset of methods
    run_capture actually calls: communicate / kill / returncode."""

    def __init__(self, returncode: int, stdout: bytes = b"", stderr: bytes = b"", hang: bool = False):
        self._returncode = returncode
        self._stdout = stdout
        self._stderr = stderr
        self._hang = hang
        self.killed = False

    @property
    def returncode(self) -> int:
        return self._returncode

    async def communicate(self) -> tuple[bytes, bytes]:
        if self._hang and not self.killed:
            # Raise directly so the test exercises the kill-and-drain path without
            # burning real wall-clock time on the caller's asyncio.timeout.
            raise TimeoutError()
        return self._stdout, self._stderr

    def kill(self) -> None:
        self.killed = True


class _BlockingProcess(_FakeProcess):
    """A pg_dump still running: communicate() returns only when the task
    awaiting it is cancelled. `started` fires once it is being awaited."""

    def __init__(self):
        super().__init__(returncode=0)
        self.started = asyncio.Event()

    async def communicate(self) -> tuple[bytes, bytes]:
        if self.killed:  # kill_and_reap draining what is left
            return b"", b""
        self.started.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


def _patch_runner(monkeypatch, process: _FakeProcess) -> list[tuple[str, ...]]:
    """Replace the module-level default runner so every run_capture call in
    this test sees the same canned process. Returns the args of each call, in
    order. A test that needs a side effect per call installs its own runner."""
    calls: list[tuple[str, ...]] = []

    async def _fake_runner(*args, **_kwargs):
        calls.append(args)
        return process
    monkeypatch.setattr(_pg_subprocess, "_default_runner", _fake_runner)
    return calls


async def test_pg_dump_nonzero_raises_integrity_and_unlinks_partial(backup_dir, monkeypatch):
    """pg_dump exits non-zero → BackupIntegrityError surfaces stderr, the
    .partial file is removed, and no final dump is left behind."""
    _patch_runner(monkeypatch, _FakeProcess(returncode=1, stderr=b"connection refused"))

    with pytest.raises(BackupIntegrityError) as excinfo:
        await backup_service.create_backup(source=BackupSource.manual)

    assert "connection refused" in str(excinfo.value)
    assert list(backup_dir.glob("*.dump")) == []
    assert list(backup_dir.glob("*.partial")) == []


async def test_pg_restore_timeout_raises_descriptive_error(monkeypatch):
    """A hanging pg_restore gets killed by the timeout, and the error says the
    database is unchanged. That claim rests on `--single-transaction`; the
    rollback itself is Postgres's, so the test pins the flag, not the outcome."""
    fake = _FakeProcess(returncode=0, hang=True)
    calls = _patch_runner(monkeypatch, fake)

    with pytest.raises(BackupRestoreError) as excinfo:
        await backup_service._run_pg_restore(Path("/tmp/fake.dump"), "fake.dump")

    assert "timeout" in str(excinfo.value).lower()
    assert "unchanged" in str(excinfo.value)
    assert fake.killed is True
    assert "--single-transaction" in calls[0]


async def _noop(*_args, **_kwargs):
    return None


def _stub_restore(monkeypatch, *, terminate, restore, record=_noop, seed=_noop) -> None:
    """restore_backup with every DB-touching step stubbed out. A restore that
    fails reads nothing of its pre-restore snapshot but the name."""
    async def _create(**_kwargs):
        return SimpleNamespace(filename="pre.dump")

    monkeypatch.setattr(backup_service, "get_backup_path", lambda name: Path("/tmp") / name)
    monkeypatch.setattr(backup_service, "create_backup", _create)
    monkeypatch.setattr(backup_service, "engine", SimpleNamespace(dispose=_noop))
    monkeypatch.setattr(backup_service, "_terminate_other_sessions", terminate)
    monkeypatch.setattr(backup_service, "_run_pg_restore", restore)
    monkeypatch.setattr(backup_service, "_merge_jobs_audit_and_record_restore", record)
    monkeypatch.setattr(backup_service, "seed_browse", seed)


async def test_restore_that_does_not_succeed_terminates_its_session(monkeypatch):
    """A cancelled restore (the request torn down at shutdown) kills pg_restore,
    but its server session can hold the restore's locks until terminated — so
    restore_backup's cleanup terminates sessions on every way a restore fails,
    not only a timeout — and records it as failed, skipping the browse re-seed."""
    events: list[str] = []
    recorded: dict = {}

    async def _terminate():
        events.append("terminate")

    async def _restore(*_args):
        events.append("restore")
        raise asyncio.CancelledError

    async def _record(**kwargs):
        recorded.update(kwargs)

    async def _seed(_session):
        events.append("seed")

    _stub_restore(monkeypatch, terminate=_terminate, restore=_restore, record=_record, seed=_seed)

    with pytest.raises(asyncio.CancelledError):
        await backup_service.restore_backup("target.dump", "admin", "admin", 1)

    assert events == ["terminate", "terminate", "restore", "terminate"]
    assert recorded["error"] == "Restore cancelled"
    assert not maintenance.is_maintenance_active()


async def test_a_cleanup_step_that_escapes_still_lifts_the_gate(monkeypatch):
    """A second cancellation, escaping a cleanup step, still lifts the gate."""
    restore_failed = False

    async def _terminate():
        if restore_failed:
            raise asyncio.CancelledError

    async def _restore(*_args):
        nonlocal restore_failed
        restore_failed = True
        raise RuntimeError("pg_restore failed")

    _stub_restore(monkeypatch, terminate=_terminate, restore=_restore)

    with pytest.raises(asyncio.CancelledError):
        await backup_service.restore_backup("target.dump", "admin", "admin", 1)

    assert not maintenance.is_maintenance_active()


async def test_cancelled_pg_dump_is_killed_and_its_partial_removed(backup_dir, monkeypatch):
    """A backup job cancelled mid-dump (the worker's shutdown) kills pg_dump
    rather than leaving it running, and removes what it had written."""
    proc = _BlockingProcess()

    async def _runner(*args, **_kwargs):
        # What a real pg_dump has written by the time it is cancelled.
        Path(args[args.index("-f") + 1]).write_bytes(b"half a dump")
        return proc
    monkeypatch.setattr(_pg_subprocess, "_default_runner", _runner)

    task = asyncio.create_task(backup_service.create_backup(source=BackupSource.manual))
    # Bounded: a create_backup that fails before pg_dump would otherwise hang the run.
    async with asyncio.timeout(5):
        await proc.started.wait()
    assert list(backup_dir.glob("*.partial")) != []
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert proc.killed is True
    assert list(backup_dir.glob("*.partial")) == []


async def test_pg_restore_nonzero_raises_with_stderr(monkeypatch):
    """pg_restore exits non-zero (e.g. dump format mismatch) → BackupRestoreError
    surfaces the stderr tail so the admin sees the real Postgres complaint."""
    _patch_runner(monkeypatch, _FakeProcess(returncode=1, stderr=b"unsupported version"))

    with pytest.raises(BackupRestoreError) as excinfo:
        await backup_service._run_pg_restore(Path("/tmp/fake.dump"), "fake.dump")

    assert "unsupported version" in str(excinfo.value)


async def test_check_integrity_returns_corrupt_on_nonzero(monkeypatch):
    """pg_restore --list exits non-zero → integrity check classifies as corrupt."""
    _patch_runner(monkeypatch, _FakeProcess(returncode=1, stderr=b"input file is too short"))

    result = await backup_service._check_integrity(Path("/tmp/fake.dump"))
    assert result is BackupIntegrity.corrupt


async def test_check_integrity_returns_ok_on_zero(monkeypatch):
    """Zero returncode → integrity OK."""
    _patch_runner(monkeypatch, _FakeProcess(returncode=0))

    result = await backup_service._check_integrity(Path("/tmp/fake.dump"))
    assert result is BackupIntegrity.ok


async def test_terminate_other_sessions_swallows_psql_failure(monkeypatch, caplog):
    """Fire-and-forget: a non-zero psql does NOT raise; it logs a warning so
    the postmortem on a 'pg_restore hung on locks' is traceable."""
    _patch_runner(monkeypatch, _FakeProcess(returncode=2, stderr=b"psql: error: connection refused"))

    with caplog.at_level("WARNING"):
        await backup_service._terminate_other_sessions()

    assert any("Terminate-other-sessions" in r.message for r in caplog.records)


async def test_terminate_other_sessions_swallows_a_psql_that_cannot_start(monkeypatch, caplog):
    """Fire-and-forget like a failing psql: raised, a spawn failure would stop
    the restore before pg_restore, or skip the cleanup's later steps."""
    async def _no_spawn(*_args, **_kwargs):
        raise OSError("fork failed")
    monkeypatch.setattr(_pg_subprocess, "_default_runner", _no_spawn)

    with caplog.at_level("WARNING"):
        await backup_service._terminate_other_sessions()

    assert any("failed to run" in r.message for r in caplog.records)


async def test_terminate_other_sessions_gives_up_on_a_stalled_psql(monkeypatch, caplog):
    """It runs with the maintenance gate up, so a psql that never returns is
    killed at the bound and logged, never raised or waited out."""
    fake = _FakeProcess(returncode=0, hang=True)
    _patch_runner(monkeypatch, fake)

    with caplog.at_level("WARNING"):
        await backup_service._terminate_other_sessions()

    assert fake.killed is True
    assert any("exceeded" in r.message for r in caplog.records)


async def test_kill_and_reap_returns_for_a_child_nobody_is_reading():
    """A real child writing into a pipe nobody reads — the content hash's
    stdout once its reader is cancelled. Reaping it must return, not wait for
    a pipe EOF that an unread, full buffer never sees."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-c", "import sys\nwhile True: sys.stdout.write('y' * 65536)",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    await asyncio.sleep(0.2)  # the unread buffer fills and the pipe pauses

    async with asyncio.timeout(5):
        await _pg_subprocess.kill_and_reap(proc)

    assert proc.returncode is not None
