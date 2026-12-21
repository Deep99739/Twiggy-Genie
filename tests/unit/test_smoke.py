import os

import pytest
from httpx import ASGITransport, AsyncClient

from twiggy.api.app import create_app


async def test_health():
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t") as c:
        assert (await c.get("/api/health")).json() == {"ok": True}


def test_the_app_turns_off_the_agent_librarys_banner_and_version_check(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.delenv("PYDANTIC_AI_NO_BANNER", raising=False)
    monkeypatch.delenv("PYDANTIC_AI_NO_VERSION_CHECK", raising=False)
    create_app()
    assert os.environ["PYDANTIC_AI_NO_BANNER"] == "1"
    assert os.environ["PYDANTIC_AI_NO_VERSION_CHECK"] == "1"
