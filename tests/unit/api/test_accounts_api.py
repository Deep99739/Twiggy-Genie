"""In-process checks for the REST status mapping and the per-email login limit."""

from datetime import UTC, datetime
from typing import get_args

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from twiggy.api.deps import SESSION_COOKIE
from twiggy.api.v1 import status_for
from twiggy.core.accounts import save_demo_login
from twiggy.core.constants import DEMO_RATE_PER_MINUTE, LOGIN_RATE_PER_MINUTE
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


async def test_the_demo_signs_in_a_ready_user(client: AsyncClient):
    r = await client.post("/api/auth/demo", json={})
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    assert "httponly" in r.headers["set-cookie"].lower()
    assert r.json()["onboarded"] is True

    me = await client.get("/api/auth/me")
    assert me.json()["user_id"] == r.json()["user_id"]
    profile = (await client.get("/api/v1/profile")).json()["profile"]
    assert (profile["diet"], profile["allergens"]) == ("veg", ["peanut"])
    assert (profile["city"], profile["budget"]) == ("Bengaluru", 500)
    assert profile["default_address"] is not None


async def test_every_demo_visitor_gets_an_account_of_their_own(client: AsyncClient):
    first = (await client.post("/api/auth/demo", json={})).json()["user_id"]
    added = await client.post("/api/v1/cart/items", json={"dish_id": "D0001", "quantity": 1})
    assert added.status_code == 200, added.text
    client.cookies.delete(SESSION_COOKIE)
    second = (await client.post("/api/auth/demo", json={})).json()["user_id"]
    assert first != second
    assert (await client.get("/api/v1/cart")).json()["cart"]["lines"] == []


async def test_the_demo_takes_json_only_and_is_limited_per_address(client: AsyncClient):
    assert (await client.post("/api/auth/demo", data={"a": "b"})).status_code == 415
    statuses = [
        (await client.post("/api/auth/demo", json={})).status_code
        for _ in range(DEMO_RATE_PER_MINUTE + 1)
    ]
    assert statuses == [200] * DEMO_RATE_PER_MINUTE + [429]


async def test_the_published_login_works_and_can_be_put_back(
    client: AsyncClient, sessionmaker: async_sessionmaker[AsyncSession]
):
    login = {"email": "demo@example.com", "password": "a-published-password"}
    for _ in range(2):  # the second time resets the same account
        async with sessionmaker() as s:
            await save_demo_login(s, **login, now=datetime.now(UTC))
            await s.commit()
        r = await client.post("/api/auth/login", json=login)
        assert r.status_code == 200
        assert r.json()["onboarded"] is True
        changed = await client.patch("/api/v1/profile", json={"diet": "nonveg"})
        assert changed.status_code == 200, changed.text
    async with sessionmaker() as s:
        await save_demo_login(s, **login, now=datetime.now(UTC))
        await s.commit()
    assert (await client.get("/api/v1/profile")).json()["profile"]["diet"] == "veg"
