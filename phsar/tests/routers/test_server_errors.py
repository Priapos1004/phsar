"""An exception no handler claims answers a JSON 500 the browser can read, and still
reaches the server's log.

Against the real `create_app()`, so a catch-all registered outside CORS fails it, as
`test_503_carries_cors_headers_for_cross_origin_requests` does for the maintenance gate.
"""

import pytest
from httpx import ASGITransport, AsyncClient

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
