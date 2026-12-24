"""In-process checks for the REST status mapping and the per-email login limit."""

from typing import get_args

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from twiggy.api.v1 import status_for
from twiggy.core.constants import LOGIN_RATE_PER_MINUTE
from twiggy.core.types import ErrorCode
from twiggy.db.models import RateLimit

EXPECTED = {
    "invalid_input": 400,
    "not_found": 404,
    "address_not_found": 404,
    "forbidden_field": 403,
    "rate_limited": 429,
    "internal_error": 500,
}


@pytest.mark.parametrize("code", get_args(ErrorCode))
def test_every_error_code_has_a_status(code: str):
    envelope = {"ok": False, "error": {"code": code, "message": "m", "severity": "recoverable"}}
    assert status_for(envelope) == EXPECTED.get(code, 409)


def test_success_and_malformed_envelopes():
    assert status_for({"ok": True, "messages": []}) == 200
    assert status_for({"ok": False}) == 500
    assert status_for({"ok": False, "error": {"code": "made_up"}}) == 409


async def test_login_is_limited_per_email_across_addresses(client: AsyncClient, trusted_hops: int):
    email = "asha@example.in"
    r = await client.post(
        "/api/auth/signup", json={"email": email, "password": "longenough", "name": "Asha"}
    )
    assert r.status_code == 200
    statuses = []
    for i in range(LOGIN_RATE_PER_MINUTE + 1):
        r = await client.post(
            "/api/auth/login",
            json={"email": email, "password": "wrong-password"},
            headers={"x-forwarded-for": f"10.0.0.{i + 1}"},
        )
        statuses.append(r.status_code)
    assert statuses == [401] * LOGIN_RATE_PER_MINUTE + [429]
    # Another email from a fresh address is unaffected.
    other = await client.post(
        "/api/auth/login",
        json={"email": "ravi@example.in", "password": "wrong-password"},
        headers={"x-forwarded-for": "10.0.1.1"},
    )
    assert other.status_code == 401


async def test_rate_limit_keys_do_not_store_the_email(
    client: AsyncClient, sessionmaker: async_sessionmaker[AsyncSession]
):
    await client.post("/api/auth/login", json={"email": "secret@example.in", "password": "x" * 8})
    async with sessionmaker() as s:
        keys = (await s.scalars(select(RateLimit.key))).all()
    assert keys and not any("secret@example.in" in k for k in keys)
