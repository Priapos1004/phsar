"""Each `.in` file's pins against the lock compiled from it."""

import re
from pathlib import Path

import pytest

from app.services.galaxy_service import _PICKLED

pytestmark = pytest.mark.nodb

ROOT = Path(__file__).resolve().parents[1]
_PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?==([^\s;\\]+)", re.MULTILINE)
_STEMS = sorted(p.stem for p in ROOT.glob("requirements*.in"))


def _name(name: str) -> str:
    """The PEP 503 normal form, which is how the locks spell a name."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _pins(text: str) -> dict[str, set[str]]:
    """Every `name==version` line by name, with any local label dropped: the torch lock pins
    `2.13.0+cpu` on Linux for the `.in`'s `2.13.0`."""
    pins: dict[str, set[str]] = {}
    for name, version in _PIN.findall(text):
        pins.setdefault(_name(name), set()).add(version.split("+")[0])
    return pins


def _asked_for(lock: str, stem: str) -> set[str]:
    """The packages a lock records as required by its `.in` (`via -r <stem>.in`)."""
    asked, current = set(), ""
    for line in lock.splitlines():
        if pin := _PIN.match(line):
            current = _name(pin.group(1))
        elif re.search(rf"-r {re.escape(stem)}\.in$", line):
            asked.add(current)
    return asked


@pytest.mark.parametrize("stem", _STEMS)
def test_every_pin_matches_its_lock(stem):
    """Everything installs from the locks, so a pin edited, added or removed without the
    recompile its header asks for would change nothing that runs, and review would see a
    change that never happened. A requirement that is not an exact pin fails here too."""
    asked = (ROOT / f"{stem}.in").read_text()
    loose = [r for r in asked.splitlines() if r.strip() and r[0] not in "#-" and not _PIN.match(r)]
    assert not loose, f"{stem}.in asks for more than an exact pin: {loose}"
    wanted = _pins(asked)
    lock = (ROOT / f"{stem}.txt").read_text()
    locked = _pins(lock)
    drift = {name: versions for name, versions in wanted.items() if locked.get(name) != versions}
    assert not drift, f"{stem}.txt disagrees with {stem}.in, so recompile it: {drift}"
    assert _asked_for(lock, stem) == set(wanted), f"{stem}.txt was compiled from another {stem}.in"


@pytest.mark.parametrize("stem", _STEMS)
def test_every_lock_holds_back_versions_under_a_week_old(stem):
    """The hold lives only on each lock's compile command, in its header (uv.toml says why), so a
    recompile that dropped it would pass everything else and resolve unheld from then on."""
    lock = (ROOT / f"{stem}.txt").read_text()
    command = next(line for line in lock.splitlines() if "uv pip compile" in line)
    assert "--exclude-newer P7D" in command, f"{stem}.txt was compiled without the hold: {command}"


def test_every_library_a_galaxy_fit_pickles_is_pinned():
    assert set(_PICKLED) <= _pins((ROOT / "requirements.in").read_text()).keys()
