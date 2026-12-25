"""The guard for "Every request value is bounded" in `.claude/rules/backend.md`: the walk finds an
input without a limit, the tables send values past most limits."""

import json
import re
from math import inf, nan
from uuid import UUID

import pytest

from app.core.dependencies import get_current_user, require_jobs_cron_token
from app.models.users import RoleType, Users
from app.schemas.common_schema import BULK_MEDIA_LIMIT

pytestmark = pytest.mark.nodb

ID = str(UUID(int=0))
# Long enough for every minimum.
NULL = "abcdefgh\0"
SURROGATE = "abcdefgh\ud800"
INT = [-1, 2**31]
UUIDS = [ID] * (BULK_MEDIA_LIMIT + 1)


def _text(limit):
    return ["x" * (limit + 1), NULL, SURROGATE]


# A route, a field and the values past its limit. The rest of the body is left out: every refused
# field is in the answer.
BODIES = [
    ("POST /auth/register", "username", ["ab", "a b c", "someone\n", *_text(32)]),
    ("POST /auth/register", "password", ["x" * 7, *_text(128)]),
    ("POST /auth/register", "registration_token", _text(100)),
    ("DELETE /users/account", "password", _text(1000)),
    ("PUT /ratings/media", "rating", [-0.1, 10.1, nan, inf]),
    ("PUT /ratings/media", "note", _text(1000)),
    ("PUT /ratings/media", "episodes_watched", INT),
    ("PUT /ratings/bulk", "rating", [-0.1, 10.1, nan, inf]),
    ("PUT /ratings/bulk", "note", _text(1000)),
    ("PUT /ratings/bulk", "media_uuids", [[], UUIDS]),
    ("POST /ratings/bulk-delete", "media_uuids", [[], UUIDS]),
    ("PUT /watchlist/media", "priority", [0, 4]),
    ("PUT /watchlist/media", "note", _text(1000)),
    ("PUT /watchlist/bulk", "priority", [0, 4]),
    ("PUT /watchlist/bulk", "note", _text(1000)),
    ("PUT /watchlist/bulk", "media_uuids", [[], UUIDS]),
    ("POST /watchlist/bulk-delete", "media_uuids", [[], UUIDS]),
    ("POST /watchlist/tags", "name", ["", "  ", *_text(50)]),
    ("POST /watchlist/tags", "color", ["#12345", "#1234567", "#00000g", "#000000\n"]),
    ("PATCH /watchlist/tags", "name", ["", "  ", *_text(50)]),
    ("PATCH /watchlist/tags", "color", ["#12345", "#1234567", "#00000g", "#000000\n"]),
    ("POST /jobs/scrape", "query", ["", "abc", "  abc  ", *_text(200)]),
    ("POST /jobs/scrape", "mal_id", [0, 2**31]),
    ("POST /admin/backups", "label", _text(40)),
    ("PATCH /admin/backups", "name", _text(60)),
    ("POST /admin/backups/restore", "confirm", _text(200)),
    ("POST /admin/delete-candidates/remove", "confirm", _text(200)),
    ("POST /admin/galaxy/rebuild", "confirm", _text(200)),
    ("PATCH /admin/galaxy/groups", "name", _text(60)),
]
# The same for a query param, which a surrogate can't reach.
PARAMS = [
    ("GET /admin/jobs", "user_id", INT),
    ("GET /admin/jobs", "offset", INT),
    ("GET /admin/jobs", "created_after", ["1899-12-31T23:59:59Z", "2201-01-01T00:00:00Z"]),
    ("GET /admin/jobs", "created_before", ["0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00"]),
    ("GET /ratings", "offset", INT),
    ("POST /admin/jobs/schedule-seasonal", "year", [1916, 2201]),
    ("GET /admin/backups/download", "filename", ["x" * 201, NULL]),
    ("DELETE /admin/backups", "filename", ["x" * 201, NULL]),
    ("PATCH /admin/backups", "filename", ["x" * 201, NULL]),
    ("POST /admin/backups/restore", "filename", ["x" * 201, NULL]),
    ("GET /browse/carousels/x", "on", ["x" * 101, NULL, ["x"] * 101]),
    ("GET /browse/carousels/x", "off", ["x" * 101, NULL, ["x"] * 101]),
]


def _cases(table):
    return [
        pytest.param(*route.split(" "), field, value, id=f"{route}-{field}-{ascii(value)[:20]}")
        for route, field, values in table
        for value in values
    ]


@pytest.fixture
def db_session():
    """None in place of a session, so a value let through fails in its handler."""


@pytest.fixture
def admin(asgi_app, client):
    """The client, signed in as an admin nothing stored; `client` clears the overrides."""
    asgi_app.dependency_overrides[get_current_user] = lambda: Users(id=1, username="probe", role=RoleType.Admin)
    asgi_app.dependency_overrides[require_jobs_cron_token] = lambda: None
    return client


def _refused(res, field):
    assert res.status_code == 422, res.text
    assert any(field in error["loc"] for error in res.json()["detail"]), res.text


@pytest.mark.parametrize(("method", "url", "field", "value"), _cases(BODIES))
async def test_a_body_value_past_its_limit_is_refused(admin, method, url, field, value):
    # Not httpx's `json=`, which can't send a surrogate or a NaN.
    body = json.dumps({field: value})
    _refused(await admin.request(method, url, content=body, headers={"Content-Type": "application/json"}), field)


@pytest.mark.parametrize(("method", "url", "field", "value"), _cases(PARAMS))
async def test_a_query_value_past_its_limit_is_refused(admin, method, url, field, value):
    _refused(await admin.request(method, url, params={field: value}), field)


@pytest.mark.parametrize(("field", "value"), [
    ("username", "x" * 201), ("username", NULL), ("password", "x" * 1001), ("password", NULL),
])
async def test_a_login_past_its_limit_is_refused(admin, field, value):
    _refused(await admin.post("/auth/login", data={field: value}), field)


@pytest.mark.parametrize(("url", "field"), [("/browse/carousels/{}", "key"), ("/browse/moods/{}", "mood")])
@pytest.mark.parametrize("value", ["x" * 101, "a%00b"])
async def test_a_path_value_past_its_limit_is_refused(admin, url, field, value):
    _refused(await admin.get(url.format(value)), field)


async def test_an_overlong_bulk_list_is_refused_once_not_per_bad_item(admin):
    res = await admin.post("/ratings/bulk-delete", json={"media_uuids": ["x"] * (BULK_MEDIA_LIMIT + 1)})
    assert res.status_code == 422
    assert len(res.json()["detail"]) == 1


# Inputs with no limit the walk can see, each with why that is safe.
EXCEPTIONS = {
    ("GET /filters/verify-token", "token"): "the service answers any bad token with a 400 that says so",
    ("POST /admin/backups/upload", "body.file"): "a dump's bytes, never held as text",
}


def test_every_input_has_a_limit(asgi_app):
    spec = asgi_app.openapi()

    def unbounded(schema, name):
        """The inputs under `schema` that take a value of any size, or text of null bytes alone, by name."""
        def has(*names):
            return any(n in schema for n in names)

        if "$ref" in schema:
            return unbounded(spec["components"]["schemas"][schema["$ref"].rsplit("/", 1)[-1]], name)
        if "anyOf" in schema:
            return [bad for option in schema["anyOf"] for bad in unbounded(option, name)]
        if "contentSchema" in schema:  # JSON text, bounded by what it parses to
            return unbounded(schema["contentSchema"], name)
        if has("enum", "const"):
            return []
        match schema.get("type"):
            case "null" | "boolean":
                return []
            case "string" if schema.get("format") == "uuid":
                return []
            case "string" if schema.get("format") == "date-time":
                return [] if has("formatMinimum") and has("formatExclusiveMaximum") else [name]
            case "string":
                bounded = has("pattern") and has("maxLength")
                return [] if bounded and not re.search(schema["pattern"], "\0" * schema["maxLength"]) else [name]
            case "integer" | "number":
                bounded = has("minimum", "exclusiveMinimum") and has("maximum", "exclusiveMaximum")
                return [] if bounded else [name]
            case "array":
                return [*([] if has("maxItems") else [name]), *unbounded(schema["items"], f"{name}[]")]
            case "object" if not schema.get("additionalProperties"):
                fields = schema.get("properties", {}).items()
                return [bad for key, sub in fields for bad in unbounded(sub, f"{name}.{key}")]
        return [name]

    found = set()
    for path, operations in spec["paths"].items():
        for method, operation in operations.items():
            # The cron routes' raw header is only compared with the token, never stored.
            inputs = [(p["name"], p["schema"]) for p in operation.get("parameters", []) if p["name"] != "authorization"]
            inputs += [("body", c["schema"]) for c in operation.get("requestBody", {}).get("content", {}).values()]
            found |= {(f"{method.upper()} {path}", bad) for name, schema in inputs for bad in unbounded(schema, name)}
    assert found == EXCEPTIONS.keys(), "bound the input with a type from `common_schema.py`, or drop its exception"
