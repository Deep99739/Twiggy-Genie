"""Web accounts end to end: sign-up, login, cookie sessions, CSRF rules and personal tokens.

Everything goes over HTTP to the live server on the real test database.
"""

import asyncio
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.e2e.conftest import McpFactory, MintToken, call, local_only, sign_up
from twiggy.core.constants import LOGIN_RATE_PER_MINUTE, SESSION_TTL_DAYS
from twiggy.core.tokens import hash_token
from twiggy.db.models import Session

PASSWORD = "longenough"
COOKIE = "twiggy_session"
GENERIC_401 = {"error": {"code": "invalid_credentials", "message": "Invalid email or password"}}
MCP_HDR = {"content-type": "application/json", "accept": "application/json, text/event-stream"}
TOOLS_LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


def _email() -> str:
    return f"user-{secrets.token_hex(6)}@example.in"


@asynccontextmanager
async def _browser(base_url: str) -> AsyncIterator[httpx.AsyncClient]:
    """A client that keeps cookies, like a browser tab."""
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        yield http


async def _sign_up(http: httpx.AsyncClient, email: str | None = None) -> dict[str, Any]:
    r = await sign_up(http, {"email": email or _email(), "password": PASSWORD, "name": "A"})
    assert r.status_code == 200, r.text
    return r.json()


async def _fresh_minute() -> None:
    """Rate limits use fixed one-minute windows; start near the beginning of one."""
    if time.time() % 60 > 45:
        await asyncio.sleep(60 - time.time() % 60 + 0.5)


async def _mcp_status(base_url: str, token: str) -> int:
    async with httpx.AsyncClient(timeout=30) as http:
        r = await http.post(
            f"{base_url}/mcp",
            headers={**MCP_HDR, "authorization": f"Bearer {token}"},
            json=TOOLS_LIST,
        )
    return r.status_code


# --- sign-up ------------------------------------------------------------------------------------


async def test_signup_sets_a_safe_cookie(base_url: str):
    local = f"A-{secrets.token_hex(4)}"
    async with _browser(base_url) as http:
        r = await sign_up(http, {"email": f"{local}@B.in", "password": PASSWORD, "name": "A"})
    cookie = r.headers["set-cookie"].lower()
    assert r.status_code == 200 and "httponly" in cookie and "samesite=lax" in cookie
    assert cookie.startswith(f"{COOKIE}=") and "path=/" in cookie
    assert f"max-age={SESSION_TTL_DAYS * 86400}" in cookie
    body = r.json()
    expected = {"email": f"{local.lower()}@b.in", "name": "A", "onboarded": False}
    assert body == {"user_id": body["user_id"], **expected}
    assert body["user_id"].startswith("usr_")
    assert r.cookies[COOKIE] not in r.text


@local_only
async def test_signup_rejections(base_url: str):
    async with _browser(base_url) as http:
        email = _email()
        await _sign_up(http, email)
        cases = [
            {"email": email.upper(), "password": PASSWORD, "name": "A"},  # taken, any case
            {"email": _email(), "password": "short", "name": "A"},
            {"email": "nope", "password": PASSWORD, "name": "A"},
            {"email": _email(), "password": PASSWORD, "name": ""},
            {"email": _email(), "password": 12345678, "name": "A"},
            {"email": _email(), "password": PASSWORD},
        ]
        for body in cases:
            r = await http.post("/api/auth/signup", json=body)
            assert r.status_code == 400, (body, r.text)
            assert r.json()["error"]["code"] == "invalid_input"
            assert "set-cookie" not in r.headers
            assert PASSWORD not in r.text
        bad_json = await http.post(
            "/api/auth/signup", content=b"{", headers={"content-type": "application/json"}
        )
        assert bad_json.status_code == 400
        form = await http.post(
            "/api/auth/signup", data={"email": _email(), "password": PASSWORD, "name": "A"}
        )
        assert form.status_code == 415


@local_only
async def test_signup_is_rate_limited_per_ip(base_url: str):
    await _fresh_minute()
    async with _browser(base_url) as http:
        # Invalid bodies still count, and skip the password hashing.
        responses = [
            await http.post(
                "/api/auth/signup", json={"email": _email(), "password": "x", "name": "A"}
            )
            for _ in range(LOGIN_RATE_PER_MINUTE + 1)
        ]
    assert [r.status_code for r in responses] == [400] * LOGIN_RATE_PER_MINUTE + [429]
    r = responses[-1]
    assert int(r.headers["retry-after"]) >= 1
    assert r.json()["error"]["code"] == "rate_limited"


# --- sessions -----------------------------------------------------------------------------------


async def test_me_profile_and_logout(base_url: str):
    async with _browser(base_url) as http:
        account = await _sign_up(http)
        me = await http.get("/api/auth/me")
        assert me.status_code == 200 and me.json() == account
        profile = await http.get("/api/v1/profile")
        assert profile.status_code == 200
        assert profile.json()["profile"]["diet"] == "nonveg"
        assert profile.json()["profile"]["default_address"]["city"] == "Bengaluru"
        old_cookie = http.cookies[COOKIE]

        out = await http.post("/api/auth/logout", json={})
        assert out.status_code == 200
        assert f'{COOKIE}=""' in out.headers["set-cookie"] or "max-age=0" in (
            out.headers["set-cookie"].lower()
        )
        assert (await http.get("/api/auth/me")).status_code == 401

    # The old cookie is dead on the server, not just forgotten by the browser.
    async with _browser(base_url) as replay:
        replay.cookies.set(COOKIE, old_cookie)
        for path in ("/api/auth/me", "/api/v1/profile", "/api/v1/cart"):
            r = await replay.get(path)
            assert r.status_code == 401, path


async def test_login_sets_a_new_session(base_url: str):
    email = _email()
    async with _browser(base_url) as http:
        account = await _sign_up(http, email)
    async with _browser(base_url) as http:
        r = await http.post("/api/auth/login", json={"email": email.upper(), "password": PASSWORD})
        assert r.status_code == 200, r.text
        assert r.json() == account
        assert "httponly" in r.headers["set-cookie"].lower()
        assert (await http.get("/api/auth/me")).json()["user_id"] == account["user_id"]


@local_only
async def test_login_errors_are_generic_and_rate_limited(base_url: str):
    await _fresh_minute()
    email = _email()
    async with _browser(base_url) as http:
        await _sign_up(http, email)
    async with _browser(base_url) as http:
        wrong = await http.post("/api/auth/login", json={"email": email, "password": "wrongpass"})
        unknown = await http.post("/api/auth/login", json={"email": _email(), "password": PASSWORD})
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json() == unknown.json() == GENERIC_401
        assert "set-cookie" not in wrong.headers
        responses = [
            await http.post("/api/auth/login", json={"email": email, "password": "nope1234"})
            for _ in range(LOGIN_RATE_PER_MINUTE - 1)
        ]
        assert [r.status_code for r in responses] == [401] * (LOGIN_RATE_PER_MINUTE - 2) + [429]
        r = responses[-1]
        assert int(r.headers["retry-after"]) >= 1
        # Even the right password is refused while limited.
        right = await http.post("/api/auth/login", json={"email": email, "password": PASSWORD})
        assert right.status_code == 429


async def test_login_rejects_malformed_bodies(base_url: str):
    async with _browser(base_url) as http:
        for body in ({"email": 5, "password": PASSWORD}, {"email": _email()}, [1]):
            r = await http.post("/api/auth/login", json=body)
            assert r.status_code in (400, 401), r.text
        form = await http.post("/api/auth/login", data={"email": _email(), "password": PASSWORD})
        assert form.status_code == 415


@local_only
async def test_expired_session_is_refused(
    base_url: str, sessionmaker: async_sessionmaker[AsyncSession]
):
    async with _browser(base_url) as http:
        await _sign_up(http)
        token = http.cookies[COOKIE]
        assert (await http.get("/api/auth/me")).status_code == 200
        async with sessionmaker() as s:
            await s.execute(
                update(Session)
                .where(Session.token_hash == hash_token(token))
                .values(expires_at=Session.expires_at - timedelta(days=SESSION_TTL_DAYS + 1))
            )
            await s.commit()
        assert (await http.get("/api/auth/me")).status_code == 401
        assert (await http.get("/api/v1/cart")).status_code == 401


async def test_unauthenticated_answers(base_url: str):
    async with _browser(base_url) as http:
        r = await http.get("/api/auth/me")
        assert r.status_code == 401
        assert r.headers["www-authenticate"].startswith("Bearer")
        assert r.json()["error"]["code"] == "unauthorized"
        http.cookies.set(COOKIE, "made-up")
        assert (await http.get("/api/auth/me")).status_code == 401
        # Logging out without a session is harmless.
        assert (await http.post("/api/auth/logout", json={})).status_code == 200


async def test_me_accepts_a_bearer_token(base_url: str, mint_token: MintToken):
    token = await mint_token(diet="veg")
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        r = await http.get("/api/auth/me", headers={"authorization": f"Bearer {token}"})
    assert r.status_code == 200
    assert r.json()["onboarded"] is True and r.json()["user_id"].startswith("usr_")


# --- CSRF ---------------------------------------------------------------------------------------


async def test_cookie_posts_need_json(base_url: str):
    async with _browser(base_url) as http:
        await _sign_up(http)
        form = await http.post("/api/v1/cart/items", data={"dish_id": "D0001", "quantity": "1"})
        assert form.status_code == 415
        plain = await http.post(
            "/api/v1/cart/items",
            content=b'{"dish_id": "D0001"}',
            headers={"content-type": "text/plain"},
        )
        assert plain.status_code == 415
        assert (await http.post("/api/v1/tokens", data={"label": "x"})).status_code == 415
        assert (await http.patch("/api/v1/profile", data={"diet": "veg"})).status_code == 415
        assert (await http.get("/api/v1/cart")).json()["cart"]["lines"] == []

        # A DELETE without a body needs the fetch header (or a JSON content type).
        assert (await http.delete("/api/v1/cart")).status_code == 415
        cleared = await http.delete("/api/v1/cart", headers={"x-requested-with": "fetch"})
        assert cleared.status_code == 200

        added = await http.post("/api/v1/cart/items", json={"dish_id": "D0001"})
        assert added.status_code == 200 and added.json()["cart"]["bill"]["total"] == 343

        # A forged logout does not end the session.
        assert (await http.post("/api/auth/logout", data={})).status_code == 415
        assert (await http.get("/api/auth/me")).status_code == 200


async def test_bearer_requests_are_exempt_from_the_json_rule(base_url: str, mint_token: MintToken):
    auth = {"authorization": f"Bearer {await mint_token(diet='veg')}"}
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        form = await http.post("/api/v1/cart/items", data={"dish_id": "D0001"}, headers=auth)
        assert form.status_code == 400  # not JSON, so not a valid body; but not 415
        assert form.json()["error"]["code"] == "invalid_input"
        assert (await http.delete("/api/v1/cart", headers=auth)).status_code == 200


# --- onboarding and addresses -------------------------------------------------------------------


async def test_onboarding_through_the_profile(base_url: str):
    async with _browser(base_url) as http:
        await _sign_up(http)
        r = await http.patch(
            "/api/v1/profile",
            json={"diet": "Vegan", "allergens": ["peanuts", "kiwi"], "city": "bombay"},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is True
        assert body["profile"]["diet"] == "veg" and body["profile"]["city"] == "Mumbai"
        assert {"dairy", "egg", "peanut"} <= set(body["profile"]["allergens"])
        assert [m["code"] for m in body["messages"]] == ["allergen_untracked"]
        assert (await http.get("/api/auth/me")).json()["onboarded"] is True
        bad = await http.patch("/api/v1/profile", json={"diet": "keto"})
        assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_input"


async def test_default_address_follows_the_user(base_url: str, mcp: McpFactory):
    """Onboarding to Pune moves the starting Home there; a new default address is used."""
    async with _browser(base_url) as http:
        await _sign_up(http)
        r = await http.patch("/api/v1/profile", json={"city": "Pune", "diet": "veg"})
        assert r.status_code == 200, r.text
        home = r.json()["profile"]["default_address"]
        assert (home["label"], home["line"], home["city"]) == ("Home", "Pune city centre", "Pune")

        found = (await http.get("/api/v1/restaurants", params={"limit": "20"})).json()
        assert found["ok"] is True and found["restaurants"], found
        assert all(h["city"] == "Pune" for h in found["restaurants"])
        assert all(h["distance_km"] < 40 for h in found["restaurants"]), found["restaurants"]
        dish = found["restaurants"][0]["matching_dishes"][0]
        added = await http.post("/api/v1/cart/items", json={"dish_id": dish["id"]})
        assert added.status_code == 200, added.text

        async def deliver_to() -> dict[str, Any]:
            r = await http.post("/api/v1/orders/preview", json={})
            assert r.status_code == 200, r.text
            body = r.json()
            assert "far_restaurant" not in {m["code"] for m in body["messages"]}, body
            return body["order_preview"]["deliver_to"]

        first = await deliver_to()
        assert first["city"] == "Pune" and first["address_id"] == home["address_id"]

        flat = await http.post(
            "/api/v1/addresses",
            json={
                "label": "Flat",
                "line": "FC Road",
                "city": "Pune",
                "lat": 18.52,
                "lng": 73.84,
                "make_default": True,
            },
        )
        assert flat.status_code == 200, flat.text
        flat_id = flat.json()["address"]["address_id"]
        assert (await deliver_to())["address_id"] == flat_id
        listed = (await http.get("/api/v1/addresses")).json()["addresses"]
        assert [a["address_id"] for a in listed][0] == flat_id

        # Genie's path: the same tool over MCP, with no address_id, delivers there too.
        minted = await http.post("/api/v1/tokens", json={"label": "e2e"})
        async with mcp(minted.json()["token"]) as client:
            preview = await call(client, "preview_order")
        assert preview["ok"] is True and preview["order_preview"]["deliver_to"]["line"] == "FC Road"

        back = await http.patch(
            f"/api/v1/addresses/{home['address_id']}", json={"make_default": True}
        )
        assert back.status_code == 200 and back.json()["address"] == home, back.text
        assert (await deliver_to())["address_id"] == home["address_id"]

        missing = await http.patch("/api/v1/addresses/adr_missing", json={"make_default": True})
        assert missing.status_code == 404
        assert missing.json()["ok"] is False
        assert missing.json()["error"]["code"] == "address_not_found"
        unset = await http.patch(f"/api/v1/addresses/{flat_id}", json={"make_default": False})
        assert unset.status_code == 400 and unset.json()["error"]["code"] == "invalid_input"


async def test_addresses(base_url: str):
    async with _browser(base_url) as http:
        await _sign_up(http)
        near = await http.post(
            "/api/v1/addresses",
            json={
                "label": "Work",
                "line": "MG Road",
                "city": "Bengaluru",
                "lat": 12.97,
                "lng": 77.6,
            },
        )
        assert near.status_code == 200 and near.json()["messages"] == []
        far = await http.post(
            "/api/v1/addresses",
            json={"label": "Odd", "line": "X", "city": "Bengaluru", "lat": 19.06, "lng": 72.88},
        )
        assert far.status_code == 200
        assert [m["code"] for m in far.json()["messages"]] == ["address_moved_to_city_centre"]
        paris = await http.post(
            "/api/v1/addresses", json={"label": "P", "line": "Rue", "city": "Paris"}
        )
        assert paris.status_code == 400
        listed = (await http.get("/api/v1/addresses")).json()
        assert listed["ok"] is True
        assert [a["label"] for a in listed["addresses"]][0] == "Home"
        assert {a["label"] for a in listed["addresses"]} == {"Home", "Work", "Odd"}

        # The new address can be ordered to.
        work = near.json()["address"]["address_id"]
        await http.post("/api/v1/cart/items", json={"dish_id": "D0001"})
        preview = await http.post("/api/v1/orders/preview", json={"address_id": work})
        assert preview.status_code == 200, preview.text
        assert preview.json()["order_preview"]["deliver_to"]["address_id"] == work


# --- personal tokens ----------------------------------------------------------------------------


async def test_personal_token_lifecycle(base_url: str, mcp: McpFactory):
    async with _browser(base_url) as http:
        account = await _sign_up(http)
        minted = await http.post("/api/v1/tokens", json={"label": "Claude Desktop"})
        assert minted.status_code == 200, minted.text
        body = minted.json()
        assert set(body) == {"id", "token", "label", "created_at", "can_order"}
        token = body["token"]
        assert token.startswith("twg_") and body["label"] == "Claude Desktop"

        # The token reaches the same account over MCP and REST.
        async with mcp(token) as client:
            profile = await call(client, "get_profile")
            assert profile["ok"] is True and profile["profile"]["city"] == "Bengaluru"
            await call(client, "add_to_cart", dish_id="D0001")
        cart = (await http.get("/api/v1/cart")).json()
        assert [line["dish_id"] for line in cart["cart"]["lines"]] == ["D0001"]
        async with httpx.AsyncClient(base_url=base_url, timeout=30) as other:
            me = await other.get("/api/auth/me", headers={"authorization": f"Bearer {token}"})
            assert me.json()["user_id"] == account["user_id"]

        listed = await http.get("/api/v1/tokens")
        assert listed.status_code == 200 and token not in listed.text
        (entry,) = listed.json()["tokens"]
        assert set(entry) == {
            "id",
            "label",
            "created_at",
            "last_used_at",
            "expires_at",
            "can_order",
        }
        assert entry["id"] == body["id"] and entry["last_used_at"] is not None

        gone = await http.delete(
            f"/api/v1/tokens/{body['id']}", headers={"x-requested-with": "fetch"}
        )
        assert gone.status_code == 200
        assert await _mcp_status(base_url, token) == 401
        async with httpx.AsyncClient(base_url=base_url, timeout=30) as other:
            r = await other.get("/api/v1/cart", headers={"authorization": f"Bearer {token}"})
            assert r.status_code == 401
        assert (await http.get("/api/v1/tokens")).json()["tokens"] == []
        again = await http.delete(
            f"/api/v1/tokens/{body['id']}", headers={"x-requested-with": "fetch"}
        )
        assert again.status_code == 404


async def test_tokens_cannot_be_revoked_by_someone_else(base_url: str):
    async with _browser(base_url) as asha, _browser(base_url) as ravi:
        await _sign_up(asha)
        await _sign_up(ravi)
        minted = (await asha.post("/api/v1/tokens", json={"label": "cli"})).json()
        r = await ravi.delete(
            f"/api/v1/tokens/{minted['id']}", headers={"x-requested-with": "fetch"}
        )
        assert r.status_code == 404
        assert await _mcp_status(base_url, minted["token"]) == 200
        assert (await ravi.get("/api/v1/tokens")).json()["tokens"] == []


async def test_tokens_routes_reject_bearer_auth(base_url: str, mint_token: MintToken):
    eval_token = await mint_token()
    async with _browser(base_url) as http:
        await _sign_up(http)
        personal = (await http.post("/api/v1/tokens", json={"label": "x"})).json()
    for token in (eval_token, personal["token"]):
        auth = {"authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(base_url=base_url, timeout=30) as bare:
            assert (await bare.get("/api/v1/tokens", headers=auth)).status_code == 401
            assert (
                await bare.post("/api/v1/tokens", json={"label": "y"}, headers=auth)
            ).status_code == 401
            assert (
                await bare.delete(f"/api/v1/tokens/{personal['id']}", headers=auth)
            ).status_code == 401
    # Still alive: the refused DELETE did nothing.
    assert await _mcp_status(base_url, personal["token"]) == 200


async def test_a_bearer_header_beside_a_cookie_cannot_reach_tokens(
    base_url: str, mint_token: MintToken
):
    eval_token = await mint_token()
    async with _browser(base_url) as http:
        await _sign_up(http)
        r = await http.get("/api/v1/tokens", headers={"authorization": f"Bearer {eval_token}"})
        assert r.status_code == 401
        assert (await http.get("/api/v1/tokens")).status_code == 200
