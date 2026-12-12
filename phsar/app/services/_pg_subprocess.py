"""Subprocess seam for pg_dump / pg_restore / psql calls in backup_service.

Exists so failure branches (non-zero returncode, timeout, corrupt-archive
stderr) can be exercised in tests without real Postgres binaries. Real call
sites use the module-level _default_runner (asyncio.create_subprocess_exec);
tests monkeypatch it to a fake that returns canned process objects.
"""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable

SubprocessRunner = Callable[..., Awaitable[asyncio.subprocess.Process]]

_default_runner: SubprocessRunner = asyncio.create_subprocess_exec


async def kill_and_reap(proc: asyncio.subprocess.Process) -> None:
    """Kill a child and wait for it, for a caller leaving its wait early — an
    error, a timeout, or the task being cancelled (a job or request torn down
    at shutdown). Without it the child outlives the task that started it."""
    # The child may have exited between the wait and here.
    with contextlib.suppress(ProcessLookupError):
        proc.kill()
    # Not `wait()`: it returns only once every pipe has reached EOF, and a pipe
    # whose reader was just cancelled stops being read once its buffer fills,
    # so wait() would hang for good. communicate() drains what is left.
    await proc.communicate()


async def run_capture(
    args: list[str],
    env: dict[str, str],
    capture_stdout: bool = True,
) -> tuple[int, bytes, bytes]:
    """Run a subprocess to completion and return (returncode, stdout, stderr).

    Any way out of the wait kills and reaps the process first, so a caller
    bounds it with `asyncio.timeout`: the timeout's cancellation stops the
    child too. Translation into domain errors (BackupIntegrityError etc.) is
    the caller's job.
    """
    proc = await _default_runner(
        *args,
        env=env,
        stdout=asyncio.subprocess.PIPE if capture_stdout else asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await proc.communicate()
    except BaseException:
        await kill_and_reap(proc)
        raise
    if proc.returncode is None:
        # communicate() returning without setting returncode would be an asyncio
        # contract violation — fail loudly rather than silently mapping to 0.
        raise RuntimeError(f"Subprocess exited without a returncode: {args[0]!r}")
    return proc.returncode, stdout or b"", stderr or b""
