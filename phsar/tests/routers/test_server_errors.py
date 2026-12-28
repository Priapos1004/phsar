"""An exception no handler claims answers a JSON 500 the browser can read, and still
reaches the server's log; a refused request answers a 422 whatever it held.

Against the real `create_app()`, so a catch-all registered outside CORS fails it, as
`test_503_carries_cors_headers_for_cross_origin_requests` does for the maintenance gate.
"""

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, ConfigDict, Field

from app.main import create_app

pytestmark = pytest.mark.nodb

ORIGIN = "http://localhost:5173"


async def test_an_unhandled_exception_answers_a_json_500_with_cors_headers_and_is_re_raised():
    app = create_app()

    @app.get("/boom")
    async def boom():
        raise RuntimeError("secret internals")

    # The response the browser gets.
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        res = await c.get("/boom", headers={"Origin": ORIGIN})

    assert res.status_code == 500
    assert res.json() == {"detail": "Something went wrong on the server."}
    assert res.headers.get("access-control-allow-origin") == ORIGIN
    assert "secret" not in res.text

    # And the exception still leaves the app, which is how the server logs its traceback.
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        with pytest.raises(RuntimeError, match="secret internals"):
            await c.get("/boom")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    n: float = Field(default=0, ge=0, le=10)


def _strict_app():
    app = create_app()

    @app.post("/strict")
    async def strict(body: _Strict):
        return body

    return app


@pytest.mark.parametrize("body", [
    '{"n": NaN}', '{"n": 1e999}', '{"n": "\\ud800"}', '{"\\ud800": 1}',
], ids=["nan", "infinity", "surrogate_value", "surrogate_name"])
async def test_a_refused_value_json_cannot_hold_still_answers_a_422(body):
    transport = ASGITransport(app=_strict_app(), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        res = await c.post("/strict", content=body, headers={"Content-Type": "application/json"})

    assert res.status_code == 422
    (error,) = res.json()["detail"]
    assert error.keys() == {"type", "loc", "msg"}


async def test_a_body_of_unknown_keys_is_not_answered_one_by_one():
    async with AsyncClient(transport=ASGITransport(app=_strict_app()), base_url="http://test") as c:
        res = await c.post("/strict", json={f"k{i}": 1 for i in range(1000)})

    assert res.status_code == 422
    assert len(res.json()["detail"]) == 20
