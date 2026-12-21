"""/mcp's place in the app: it wins over any route added later, catch-alls included."""

from fastapi.responses import PlainTextResponse
from httpx import ASGITransport, AsyncClient

from twiggy.api.app import create_app

HDR = {"content-type": "application/json", "accept": "application/json, text/event-stream"}
RPC = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


async def test_mcp_wins_over_a_later_catch_all():
    app = create_app()

    @app.api_route("/{path:path}", methods=["GET", "POST", "DELETE"])
    async def spa_fallback(path: str) -> PlainTextResponse:
        return PlainTextResponse(f"spa:{path}")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        mcp = await c.post("/mcp", headers=HDR, json=RPC)
        other = await c.get("/some/page")
        health = await c.get("/api/health")
    # Answered by the MCP endpoint's bearer check, not by the fallback.
    assert mcp.status_code == 401
    assert mcp.headers["www-authenticate"].startswith("Bearer")
    assert other.text == "spa:some/page"
    assert health.json() == {"ok": True}
