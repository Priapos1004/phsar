"""`_database.build`'s guard: the suite drops no database but its own."""

from types import SimpleNamespace

import pytest

from app.core.config import settings
from tests import _database

pytestmark = pytest.mark.nodb


def test_a_name_postgres_would_truncate_is_never_dropped(monkeypatch):
    """A 63-byte DB_NAME with the suite's suffix truncates back to itself, the dev database,
    so the guard has to refuse it before the drop rather than catch a failure after it."""
    name = f"{'d' * _database.MAX_IDENTIFIER_BYTES}_test"
    monkeypatch.setattr(settings, "DB_NAME", name)
    monkeypatch.setattr(_database, "engine", SimpleNamespace(url=SimpleNamespace(database=name)))

    async def drop(_name: str) -> None:
        pytest.fail("the guard let the drop through")

    monkeypatch.setattr(_database, "_recreate", drop)
    with pytest.raises(RuntimeError, match="truncate"):
        _database.build()
