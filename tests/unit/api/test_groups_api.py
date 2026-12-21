"""The guest routes in-process, on the frozen test clock: the join and add rate limits."""

from typing import Any

from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import MakeUser
from twiggy.core.groups import (
    GUEST_ADD_IP_RATE_PER_MINUTE,
    GUEST_ADD_RATE_PER_MINUTE,
    JOIN_RATE_PER_MINUTE,
    MAX_GROUP_MEMBERS,
    start_group,
)
from twiggy.db.models import RateLimit


async def _open_group(make_user: MakeUser, db: AsyncSession) -> str:
    host = await make_user(diet="veg", allergens=["peanut"])
    code = (await start_group(host, restaurant_id="R001")).group.code
    await db.commit()
    return code


def _fresh(client: AsyncClient) -> AsyncClient:
    """Another browser on the same app and address: no cookies."""
    assert isinstance(client._transport, ASGITransport)
    return AsyncClient(transport=client._transport, base_url="http://test")


async def test_join_is_rate_limited_per_address(
    client: AsyncClient, make_user: MakeUser, db: AsyncSession
):
    code = await _open_group(make_user, db)
    statuses: list[int] = []
    last: dict[str, Any] = {}
    headers: dict[str, str] = {}
    for i in range(JOIN_RATE_PER_MINUTE + 1):
        async with _fresh(client) as browser:
            r = await browser.post(
                f"/api/groups/{code}/join", json={"name": f"Guest {i}", "diet": "veg"}
            )
            statuses.append(r.status_code)
            last, headers = r.json(), dict(r.headers)
    full = JOIN_RATE_PER_MINUTE - MAX_GROUP_MEMBERS
    assert statuses == [200] * MAX_GROUP_MEMBERS + [409] * full + [429]
    assert last["error"]["code"] == "rate_limited" and "retry-after" in headers


async def test_guest_adds_are_rate_limited_per_guest(
    client: AsyncClient, make_user: MakeUser, db: AsyncSession
):
    code = await _open_group(make_user, db)
    r = await client.post(f"/api/groups/{code}/join", json={"name": "Ravi", "diet": "veg"})
    assert r.status_code == 200
    statuses = []
    for i in range(GUEST_ADD_RATE_PER_MINUTE + 1):
        r = await client.post(
            f"/api/groups/{code}/items", json={"dish_id": "D0001", "quantity": 1 + i % 2}
        )
        statuses.append(r.status_code)
    assert statuses == [200] * GUEST_ADD_RATE_PER_MINUTE + [429]
    # Another guest of the same group still has their own allowance.
    async with _fresh(client) as asha:
        r = await asha.post(f"/api/groups/{code}/join", json={"name": "Asha", "diet": "veg"})
        assert r.status_code == 200
        r = await asha.post(f"/api/groups/{code}/items", json={"dish_id": "D0001", "quantity": 1})
        assert r.status_code == 200, r.text


async def _add_rows(db: AsyncSession) -> int:
    count = await db.scalar(
        select(func.count()).select_from(RateLimit).where(RateLimit.key.like("group_add%"))
    )
    return count or 0


async def test_an_unknown_cookie_is_refused_before_anything_is_counted(
    client: AsyncClient, make_user: MakeUser, db: AsyncSession
):
    code = await _open_group(make_user, db)
    for value in ("garbage", "twgst_" + "x" * 43, "twgst_" + "y" * 500):
        async with _fresh(client) as stranger:
            r = await stranger.post(
                f"/api/groups/{code}/items",
                json={"dish_id": "D0001", "quantity": 1},
                headers={"cookie": f"twiggy_guest_{code}={value}"},
            )
        assert r.status_code == 401, r.text
    await db.rollback()  # read fresh
    assert await _add_rows(db) == 0


async def test_guest_adds_are_also_rate_limited_per_address(
    client: AsyncClient, make_user: MakeUser, db: AsyncSession
):
    code = await _open_group(make_user, db)
    browsers = [_fresh(client) for _ in range(3)]
    for i, browser in enumerate(browsers):
        r = await browser.post(f"/api/groups/{code}/join", json={"name": f"G {i}", "diet": "veg"})
        assert r.status_code == 200
    per_guest = GUEST_ADD_IP_RATE_PER_MINUTE // 2
    assert per_guest <= GUEST_ADD_RATE_PER_MINUTE
    statuses = []
    for browser in browsers[:2]:
        for i in range(per_guest):
            r = await browser.post(
                f"/api/groups/{code}/items", json={"dish_id": "D0001", "quantity": 1 + i % 2}
            )
            statuses.append(r.status_code)
    assert statuses == [200] * GUEST_ADD_IP_RATE_PER_MINUTE
    r = await browsers[2].post(
        f"/api/groups/{code}/items", json={"dish_id": "D0001", "quantity": 1}
    )
    assert r.status_code == 429 and r.json()["error"]["code"] == "rate_limited"
    for browser in browsers:
        await browser.aclose()
