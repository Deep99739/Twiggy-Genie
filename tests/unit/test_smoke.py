from httpx import ASGITransport, AsyncClient

from twiggy.api.app import create_app


async def test_health():
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t") as c:
        assert (await c.get("/api/health")).json() == {"ok": True}
