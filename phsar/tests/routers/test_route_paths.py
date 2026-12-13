"""No route carries a row's id in its path (`.claude/rules/backend.md`, "A row's id goes in
the query").

Read from the OpenAPI paths rather than `.routes`, for the reason
`test_user_flows_endpoints.py` gives. A route with `include_in_schema=False` escapes it.
"""

import pytest

from app.main import create_app

pytestmark = pytest.mark.nodb

# Each names one of a closed set the app defines, never a row.
CLOSED_SET_PATHS = {
    "/browse/{page}",
    "/browse/carousels/{key}",
    "/browse/moods/{mood}",
}


def test_no_route_takes_an_id_in_its_path():
    paths = create_app().openapi()["paths"]
    assert paths.keys() >= CLOSED_SET_PATHS, "a closed-set route moved; update the allowlist"
    offenders = sorted(p for p in paths if "{" in p and p not in CLOSED_SET_PATHS)
    assert not offenders, "a row's id belongs in the query, not the path:\n" + "\n".join(offenders)
