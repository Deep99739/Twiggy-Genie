"""POST /api/eval/token through the real route, app and test database."""

import hashlib
import re
from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import Request
from httpx import AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support import Clock
from twiggy.api.deps import client_ip
from twiggy.config import get_settings
from twiggy.core.constants import EVAL_TOKEN_RATE_PER_MINUTE
from twiggy.core.tokens import verify_bearer
from twiggy.db.models import Address, ApiToken, RateLimit, User
from twiggy.db.models import Profile as ProfileRow

URL = "/api/eval/token"


async def test_route(client: AsyncClient):
    r = await client.post(
        URL, json={"diet": "jain", "allergens": [], "city": "Mumbai", "budget": 500}
    )
    assert r.status_code == 200 and "token" in r.json()
    assert (await client.post(URL, content="not json")).status_code == 400
    assert (await client.post(URL, json={"diet": "keto"})).status_code == 422
    assert (await client.post(URL, json=[1])).status_code == 400


async def test_route_token_verifies_and_is_persisted(
    client: AsyncClient, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
):
    r = await client.post(URL, json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"token", "user_id", "profile", "warnings"}
    assert re.fullmatch(r"twg_[A-Za-z0-9_-]{43}", body["token"])
    assert body["profile"]["diet"] == "veg"
    assert body["profile"]["default_address"]["city"] == "Bengaluru"

    # A fresh session sees committed rows, and the token works as a bearer token.
    async with sessionmaker() as s:
        assert await verify_bearer(s, body["token"], clock.now()) == body["user_id"]
        rows = (await s.execute(text("select * from api_tokens"))).all()
        assert body["token"] not in repr(rows)
        stored = (await s.scalars(select(ApiToken.token_hash))).one()
        assert stored == hashlib.sha256(body["token"].encode()).hexdigest()
        profile = await s.get(ProfileRow, body["user_id"])
        assert profile is not None and profile.is_eval and profile.onboarded
        user = await s.get(User, body["user_id"])
        assert user is not None and user.password_hash is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            {
                "diet": "non-veg",
                "allergens": ["peanuts", "nuts"],
                "city": "Bangalore",
                "budget": "500",
            },
            {
                "diet": "nonveg",
                "allergens": ["peanut", "tree_nut"],
                "city": "Bengaluru",
                "budget": 500,
            },
        ),
        ({}, {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": None}),
        ({"diet": "vegan"}, {"diet": "veg", "allergens": ["dairy", "egg"], "city": "Bengaluru"}),
        (
            {"diet": "Vegetarian", "city": "bombay", "budget": None, "extra": {"x": 1}},
            {"diet": "veg", "allergens": [], "city": "Mumbai", "budget": None},
        ),
    ],
)
async def test_loose_bodies_through_route(
    client: AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    raw: dict[str, Any],
    expected: dict[str, Any],
):
    r = await client.post(URL, json=raw)
    assert r.status_code == 200, r.text
    body = r.json()
    for key, value in expected.items():
        assert body["profile"][key] == value
    async with sessionmaker() as s:
        row = await s.get(ProfileRow, body["user_id"])
        assert row is not None
        for key, value in expected.items():
            assert getattr(row, key) == value
        address = (await s.scalars(select(Address).where(Address.user_id == body["user_id"]))).one()
        assert address.is_default and address.city == expected["city"]


async def test_missing_fields_warned(client: AsyncClient):
    r = await client.post(URL, json={})
    assert r.status_code == 200
    warnings = " ".join(r.json()["warnings"]).lower()
    for field in ("diet", "city", "allergens", "budget"):
        assert field in warnings


async def test_empty_body_gets_defaults(client: AsyncClient):
    r = await client.post(URL)
    assert r.status_code == 200
    assert r.json()["profile"]["diet"] == "nonveg"


@pytest.mark.parametrize("content", ["not json", "[1]", '"veg"', "null", "42", "{bad", b"\xff\xfe"])
async def test_non_object_body_is_400(
    client: AsyncClient, sessionmaker: async_sessionmaker[AsyncSession], content: str | bytes
):
    r = await client.post(URL, content=content, headers={"content-type": "application/json"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_input"
    assert r.json()["error"]["message"]
    async with sessionmaker() as s:
        assert await s.scalar(select(func.count()).select_from(User)) == 0


@pytest.mark.parametrize(
    ("raw", "field"),
    [
        ({"diet": "keto"}, "diet"),
        ({"city": "Kolkata"}, "city"),
        ({"budget": -5}, "budget"),
        ({"budget": True}, "budget"),
        ({"allergens": "peanut"}, "allergens"),
    ],
)
async def test_invalid_fields_are_422(
    client: AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    raw: dict[str, Any],
    field: str,
):
    r = await client.post(URL, json=raw)
    assert r.status_code == 422
    error = r.json()["error"]
    assert error["code"] == "invalid_input"
    assert error["message"]
    assert error["details"]["field"] == field
    async with sessionmaker() as s:
        assert await s.scalar(select(func.count()).select_from(User)) == 0


async def test_422_lists_allowed_values(client: AsyncClient):
    r = await client.post(URL, json={"city": "Kolkata"})
    assert r.json()["error"]["details"]["allowed"] == [
        "Bengaluru",
        "Chennai",
        "Delhi",
        "Hyderabad",
        "Mumbai",
        "Pune",
    ]
    r = await client.post(URL, json={"diet": "keto"})
    assert "veg" in r.json()["error"]["details"]["allowed"]


async def test_route_rate_limit(client: AsyncClient, clock: Clock):
    clock.advance(15)  # 10:00:15, so the next window opens in 45 seconds
    for _ in range(EVAL_TOKEN_RATE_PER_MINUTE):
        assert (await client.post(URL, json={})).status_code == 200
    r = await client.post(URL, json={})
    assert r.status_code == 429
    assert r.headers["retry-after"] == "45"
    assert r.json()["error"]["code"] == "rate_limited"
    assert "token" not in r.json()

    clock.advance(45)  # next minute
    assert (await client.post(URL, json={})).status_code == 200


async def test_failed_requests_still_count(client: AsyncClient):
    for i in range(EVAL_TOKEN_RATE_PER_MINUTE):
        bad = await client.post(URL, json={"diet": "keto"} if i % 2 else [1])
        assert bad.status_code in (400, 422)
    r = await client.post(URL, json={})
    assert r.status_code == 429
    assert r.headers["retry-after"] == "60"


async def test_spoofed_forwarded_for_ignored_without_trusted_proxy(client: AsyncClient):
    # TRUSTED_PROXY_HOPS defaults to 0: the header is ignored and the peer is limited.
    for i in range(EVAL_TOKEN_RATE_PER_MINUTE):
        spoof = {"x-forwarded-for": f"198.51.100.{i}"}
        assert (await client.post(URL, json={}, headers=spoof)).status_code == 200
    r = await client.post(URL, json={}, headers={"x-forwarded-for": "198.51.100.250"})
    assert r.status_code == 429


async def test_trusted_proxy_address_is_rate_limit_key(client: AsyncClient, trusted_hops: int):
    # Behind one proxy, the entry it appended (rightmost) is the client; the rest is spoofable.
    for i in range(EVAL_TOKEN_RATE_PER_MINUTE):
        spoof = {"x-forwarded-for": f"198.51.100.{i}, 203.0.113.7"}
        assert (await client.post(URL, json={}, headers=spoof)).status_code == 200
    r = await client.post(URL, json={}, headers={"x-forwarded-for": "evil, 203.0.113.7"})
    assert r.status_code == 429
    other = await client.post(URL, json={}, headers={"x-forwarded-for": "203.0.113.8"})
    assert other.status_code == 200


def _request(headers: dict[str, str], peer: tuple[str, int] | None = ("10.0.0.5", 4000)) -> Request:
    raw = [(k.encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "headers": raw, "client": peer})


def test_client_ip_ignores_header_by_default():
    assert client_ip(_request({"x-forwarded-for": "1.2.3.4"})) == "10.0.0.5"
    assert client_ip(_request({}, peer=None)) == "unknown"


def test_client_ip_with_one_trusted_hop(trusted_hops: int):
    assert client_ip(_request({"x-forwarded-for": "spoofed, 203.0.113.7"})) == "203.0.113.7"
    assert client_ip(_request({"x-forwarded-for": " 203.0.113.7 , "})) == "203.0.113.7"
    assert client_ip(_request({})) == "10.0.0.5"
    assert client_ip(_request({"x-forwarded-for": " , "})) == "10.0.0.5"


def test_client_ip_with_two_trusted_hops(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "2")
    get_settings.cache_clear()
    try:
        assert client_ip(_request({"x-forwarded-for": "spoof, 203.0.113.7, 10.1.1.1"})) == (
            "203.0.113.7"
        )
        assert client_ip(_request({"x-forwarded-for": "203.0.113.7"})) == "10.0.0.5"
    finally:
        get_settings.cache_clear()


async def test_token_only_in_200_response(client: AsyncClient, caplog: pytest.LogCaptureFixture):
    caplog.set_level("DEBUG")
    r = await client.post(URL, json={"diet": "veg"})
    token = r.json()["token"]
    assert token not in caplog.text


async def test_huge_numeric_budget_is_422(client: AsyncClient):
    r = await client.post(URL, json={"budget": "9" * 5000})
    assert r.status_code == 422
    assert r.json()["error"]["details"]["field"] == "budget"
    r = await client.post(URL, json={"budget": 10_000_001})
    assert r.status_code == 422


@pytest.mark.parametrize(
    "content",
    [
        "[" * 10_000,  # 10,000 levels deep (unterminated), under the size cap
        '{"diet": ' + "[" * 10_000,
    ],
)
async def test_deeply_nested_json_is_400(client: AsyncClient, content: str):
    r = await client.post(URL, content=content, headers={"content-type": "application/json"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_input"


async def test_nested_but_parseable_field_is_422(client: AsyncClient):
    content = '{"allergens": ' + "[" * 4_000 + "]" * 4_000 + "}"
    r = await client.post(URL, content=content, headers={"content-type": "application/json"})
    assert r.status_code == 422


async def _chunks(total: int, size: int = 1024) -> AsyncIterator[bytes]:
    for _ in range(total // size):
        yield b" " * size


@pytest.mark.parametrize("deep", [False, True])
async def test_oversized_body_is_413(
    client: AsyncClient, sessionmaker: async_sessionmaker[AsyncSession], deep: bool
):
    # 20 KB: plain padding, or a closed 10,000-deep array.
    content = (
        "[" * 10_000 + "]" * 10_000 if deep else '{"diet": "veg", "pad": "' + "x" * 20_000 + '"}'
    )
    r = await client.post(URL, content=content, headers={"content-type": "application/json"})
    assert r.status_code == 413
    assert r.json() == {"error": {"code": "invalid_input", "message": "Request body too large."}}
    async with sessionmaker() as s:
        assert await s.scalar(select(func.count()).select_from(User)) == 0
        # The rejected request still counted towards the rate limit.
        assert await s.scalar(select(RateLimit.count)) == 1


async def test_oversized_chunked_body_is_413(client: AsyncClient):
    # No content-length: the cap is enforced while reading.
    r = await client.post(URL, content=_chunks(20 * 1024))
    assert r.status_code == 413


async def test_body_at_cap_is_accepted(client: AsyncClient):
    body = '{"diet": "veg"}'
    content = body + " " * (16 * 1024 - len(body))
    r = await client.post(URL, content=content, headers={"content-type": "application/json"})
    assert r.status_code == 200
