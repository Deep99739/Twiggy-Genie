"""One-click sign-in for Claude connectors: OAuth 2.1 authorization code with PKCE, end to end.

A real server on the real test database. The consent page itself is a web page; here its
two calls (read the request, approve it) are made directly with the session cookie, as the
page makes them.
"""

import asyncio
import base64
import hashlib
import secrets
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.e2e.conftest import McpFactory, MintToken, call, local_only, run_server, sign_up
from twiggy.core.oauth import (
    CONSENT_COOKIE,
    REGISTER_RATE_PER_MINUTE,
    TOKEN_FAILURES_PER_MINUTE,
    TOKEN_RATE_PER_MINUTE_PER_IP,
)
from twiggy.core.tokens import hash_token
from twiggy.db.models import ApiToken, OAuthCode, OAuthToken

CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
RPC = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
HDR = {"content-type": "application/json", "accept": "application/json, text/event-stream"}
FORM = {"content-type": "application/x-www-form-urlencoded"}
PASSWORD = "longenough"


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


@asynccontextmanager
async def _browser(base_url: str) -> AsyncIterator[httpx.AsyncClient]:
    """A signed-in browser tab: keeps the session cookie, never follows redirects."""
    async with httpx.AsyncClient(base_url=base_url, timeout=30, follow_redirects=False) as http:
        r = await sign_up(
            http,
            {
                "email": f"oauth-{secrets.token_hex(6)}@example.in",
                "password": PASSWORD,
                "name": "A",
            },
        )
        assert r.status_code == 200, r.text
        yield http


async def _metadata(base_url: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=30) as http:
        r = await http.get(f"{base_url}/.well-known/oauth-authorization-server")
    assert r.status_code == 200, r.text
    return r.json()


async def _register(base_url: str, *redirect_uris: str, name: str = "Claude") -> dict[str, Any]:
    meta = await _metadata(base_url)
    body = {
        "client_name": name,
        "redirect_uris": list(redirect_uris or (CLAUDE_CALLBACK,)),
        "grant_types": ["authorization_code"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }
    async with httpx.AsyncClient(timeout=30) as http:
        r = await http.post(meta["registration_endpoint"], json=body)
    assert r.status_code == 201, r.text
    return r.json()


@dataclass(frozen=True)
class Flow:
    """One authorization: the client, the PKCE pair and the parameters it sent."""

    client_id: str
    redirect_uri: str
    verifier: str
    challenge: str
    state: str


async def _new_flow(base_url: str, redirect_uri: str = CLAUDE_CALLBACK) -> Flow:
    client = await _register(base_url, redirect_uri)
    verifier, challenge = _pkce()
    return Flow(client["client_id"], redirect_uri, verifier, challenge, secrets.token_urlsafe(16))


def _authorize_params(flow: Flow, base_url: str, **override: str | None) -> dict[str, str]:
    params: dict[str, str | None] = {
        "response_type": "code",
        "client_id": flow.client_id,
        "redirect_uri": flow.redirect_uri,
        "code_challenge": flow.challenge,
        "code_challenge_method": "S256",
        "state": flow.state,
        "resource": f"{base_url}/mcp",
        **override,
    }
    return {k: v for k, v in params.items() if v is not None}


async def _authorize(
    http: httpx.AsyncClient, base_url: str, flow: Flow, **override: str | None
) -> httpx.Response:
    meta = await _metadata(base_url)
    return await http.get(
        meta["authorization_endpoint"], params=_authorize_params(flow, base_url, **override)
    )


async def _consent_request(http: httpx.AsyncClient, base_url: str, flow: Flow) -> str:
    """Authorize, land on the consent page, and return the pending request's handle."""
    r = await _authorize(http, base_url, flow)
    assert r.status_code == 302, r.text
    location = r.headers["location"]
    assert location.startswith(f"{base_url}/authorize?")
    return _query(location)["request"]


async def _approve(http: httpx.AsyncClient, handle: str) -> httpx.Response:
    return await http.post(f"/api/oauth/requests/{handle}/approve", json={})


async def _code_from(http: httpx.AsyncClient, handle: str, flow: Flow) -> str:
    """Approve a pending request; the code from the redirect, which carries the state."""
    r = await _approve(http, handle)
    assert r.status_code == 200, r.text
    redirect = r.json()["redirect_to"]
    assert redirect.startswith(flow.redirect_uri + "?")
    query = _query(redirect)
    assert query["state"] == flow.state  # the state round-trips untouched
    return query["code"]


async def _code(http: httpx.AsyncClient, base_url: str, flow: Flow) -> str:
    """The whole browser half: authorize, approve, and the code from the redirect."""
    return await _code_from(http, await _consent_request(http, base_url, flow), flow)


async def _exchange(
    base_url: str,
    flow: Flow,
    code: str,
    *,
    from_ip: str | None = None,
    **override: str | None,
) -> httpx.Response:
    """POST the token request; `from_ip` sends it as if from that address (only a server
    that trusts one proxy hop believes it)."""
    meta = await _metadata(base_url)
    form: dict[str, str | None] = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": flow.redirect_uri,
        "client_id": flow.client_id,
        "code_verifier": flow.verifier,
        "resource": f"{base_url}/mcp",
        **override,
    }
    body = urlencode({k: v for k, v in form.items() if v is not None})
    headers = {**FORM, **({"x-forwarded-for": from_ip} if from_ip else {})}
    async with httpx.AsyncClient(timeout=30) as http:
        return await http.post(meta["token_endpoint"], content=body, headers=headers)


async def _mcp_status(base_url: str, token: str) -> int:
    async with httpx.AsyncClient(timeout=30) as http:
        r = await http.post(
            f"{base_url}/mcp", headers={**HDR, "authorization": f"Bearer {token}"}, json=RPC
        )
    return r.status_code


def _assert_error(r: httpx.Response, status: int, error: str) -> None:
    assert r.status_code == status, r.text
    assert r.json()["error"] == error, r.text


# --- discovery ----------------------------------------------------------------------------------


async def test_unauthenticated_mcp_points_to_metadata(base_url: str):
    async with httpx.AsyncClient(timeout=30) as http:
        missing = await http.post(f"{base_url}/mcp", json=RPC, headers=HDR)
        wrong = await http.post(
            f"{base_url}/mcp", json=RPC, headers={**HDR, "authorization": "Bearer twg_wrong"}
        )
    pointer = f'resource_metadata="{base_url}/.well-known/oauth-protected-resource/mcp"'
    for r in (missing, wrong):
        assert r.status_code == 401
        assert r.headers["www-authenticate"].startswith("Bearer ")
        assert pointer in r.headers["www-authenticate"]
    assert "error=" not in missing.headers["www-authenticate"]


async def test_protected_resource_metadata(base_url: str):
    async with httpx.AsyncClient(timeout=30) as http:
        m = (await http.get(f"{base_url}/.well-known/oauth-protected-resource/mcp")).json()
    assert m["resource"] == f"{base_url}/mcp" and len(m["authorization_servers"]) == 1
    assert m["authorization_servers"][0] == base_url
    assert m["bearer_methods_supported"] == ["header"]


async def test_authorization_server_metadata(base_url: str):
    m = await _metadata(base_url)
    assert m["issuer"] == base_url
    assert m["code_challenge_methods_supported"] == ["S256"]
    for endpoint in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
        assert m[endpoint].startswith(f"{base_url}/"), endpoint
    assert m["response_types_supported"] == ["code"]
    assert m["grant_types_supported"] == ["authorization_code"]
    assert m["token_endpoint_auth_methods_supported"] == ["none"]


async def test_base_url_comes_from_app_url_not_the_host_header(base_url: str):
    async with httpx.AsyncClient(timeout=30) as http:
        headers = {"host": "evil.example", "x-forwarded-host": "evil.example"}
        server = await http.get(
            f"{base_url}/.well-known/oauth-authorization-server", headers=headers
        )
        resource = await http.get(
            f"{base_url}/.well-known/oauth-protected-resource/mcp", headers=headers
        )
        challenge = await http.post(f"{base_url}/mcp", json=RPC, headers={**HDR, **headers})
    assert "evil.example" not in server.text + resource.text
    assert "evil.example" not in challenge.headers["www-authenticate"]
    assert server.json()["issuer"] == base_url


# --- the whole flow -----------------------------------------------------------------------------


async def test_full_code_flow_with_pkce(base_url: str, mcp: McpFactory):
    flow = await _new_flow(base_url)
    async with _browser(base_url) as http:
        handle = await _consent_request(http, base_url, flow)
        info = await http.get(f"/api/oauth/requests/{handle}")
        assert info.status_code == 200, info.text
        shown = info.json()
        assert shown["client_name"] == "Claude"
        assert shown["redirect_host"] == "claude.ai" and shown["loopback"] is False
        assert "place orders you confirm" in shown["can"]
        code = await _code_from(http, handle, flow)
    r = await _exchange(base_url, flow, code)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["token_type"] == "Bearer"
    assert body["expires_in"] == 30 * 24 * 60 * 60
    assert "refresh_token" not in body
    token = body["access_token"]
    async with mcp(token) as client:
        names = [t.name for t in await client.list_tools()]
        assert "search_restaurants" in names
        assert (await call(client, "get_profile"))["ok"] is True


async def test_token_endpoint_accepts_form_encoding(base_url: str):
    flow = await _new_flow(base_url)
    async with _browser(base_url) as http:
        code = await _code(http, base_url, flow)
    meta = await _metadata(base_url)
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": flow.redirect_uri,
        "client_id": flow.client_id,
        "code_verifier": flow.verifier,
    }
    async with httpx.AsyncClient(timeout=30) as http:
        as_json = await http.post(meta["token_endpoint"], json=form)
        # Refused before the code is looked at, so the same code still works as a form.
        _assert_error(as_json, 400, "invalid_request")
        r = await http.post(meta["token_endpoint"], data=form)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/json")
    assert r.json()["access_token"].startswith("twg_")


async def test_pkce_is_required_and_verified(base_url: str):
    flow = await _new_flow(base_url)
    async with _browser(base_url) as http:
        # Without a challenge, or with anything but S256, the client hears about it.
        for override in (
            {"code_challenge": None},
            {"code_challenge_method": None},
            {"code_challenge_method": "plain"},
            {"code_challenge": "too-short"},
        ):
            r = await _authorize(http, base_url, flow, **override)
            assert r.status_code == 302, (override, r.text)
            back = _query(r.headers["location"])
            assert r.headers["location"].startswith(flow.redirect_uri + "?")
            assert back["error"] == "invalid_request", override
            assert back["state"] == flow.state
            assert "code" not in back

        missing = await _exchange(
            base_url, flow, await _code(http, base_url, flow), code_verifier=None
        )
        _assert_error(missing, 400, "invalid_request")
        wrong = await _exchange(
            base_url, flow, await _code(http, base_url, flow), code_verifier=_pkce()[0]
        )
        _assert_error(wrong, 400, "invalid_grant")
        short = await _exchange(
            base_url, flow, await _code(http, base_url, flow), code_verifier="abc"
        )
        _assert_error(short, 400, "invalid_grant")
        good = await _exchange(base_url, flow, await _code(http, base_url, flow))
        assert good.status_code == 200, good.text


@local_only
async def test_codes_are_single_use_and_expire_in_60_seconds(
    base_url: str, sessionmaker: async_sessionmaker[AsyncSession]
):
    flow = await _new_flow(base_url)
    async with _browser(base_url) as http:
        code = await _code(http, base_url, flow)
        async with sessionmaker() as s:
            row = (await s.scalars(select(OAuthCode))).one()
        assert row.code_hash == hash_token(code) and code not in repr(row.__dict__)
        assert row.expires_at - row.created_at == timedelta(seconds=60)

        first = await _exchange(base_url, flow, code)
        assert first.status_code == 200, first.text
        again = await _exchange(base_url, flow, code)
        _assert_error(again, 400, "invalid_grant")

        # A failed attempt burns the code too: no second guess at the verifier.
        burnt = await _code(http, base_url, flow)
        _assert_error(
            await _exchange(base_url, flow, burnt, code_verifier=_pkce()[0]), 400, "invalid_grant"
        )
        _assert_error(await _exchange(base_url, flow, burnt), 400, "invalid_grant")

        stale = await _code(http, base_url, flow)
        async with sessionmaker() as s:
            await s.execute(
                update(OAuthCode)
                .where(OAuthCode.code_hash == hash_token(stale))
                .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
            )
            await s.commit()
        _assert_error(await _exchange(base_url, flow, stale), 400, "invalid_grant")


async def test_reusing_a_code_revokes_the_token_it_issued(base_url: str):
    flow = await _new_flow(base_url)
    async with _browser(base_url) as http:
        code = await _code(http, base_url, flow)
    token = (await _exchange(base_url, flow, code)).json()["access_token"]
    assert await _mcp_status(base_url, token) == 200
    # Someone replays the code (OAuth 2.1 §4.1.3): refused, and the first token dies too.
    _assert_error(await _exchange(base_url, flow, code), 400, "invalid_grant")
    assert await _mcp_status(base_url, token) == 401


@local_only
async def test_token_endpoint_limits_failures_per_client_and_ip_and_all_requests_per_ip(
    base_url: str,
):
    await _fresh_minute()
    flow = await _new_flow(base_url)
    statuses = [
        (await _exchange(base_url, flow, "not-a-code")).status_code
        for _ in range(TOKEN_FAILURES_PER_MINUTE + 1)
    ]
    assert statuses == [400] * TOKEN_FAILURES_PER_MINUTE + [429]
    meta = await _metadata(base_url)
    form = {"grant_type": "authorization_code", "client_id": "cli_nobody", "code": "x"}
    async with httpx.AsyncClient(timeout=30) as http:
        left = TOKEN_RATE_PER_MINUTE_PER_IP - TOKEN_FAILURES_PER_MINUTE - 1
        for _ in range(left):
            assert (await http.post(meta["token_endpoint"], data=form)).status_code == 401
        r = await http.post(meta["token_endpoint"], data=form)
    _assert_error(r, 429, "rate_limited")
    assert int(r.headers["retry-after"]) >= 1


@pytest.fixture(scope="module")
def proxied_server(
    sessionmaker: async_sessionmaker[AsyncSession], tmp_path_factory: pytest.TempPathFactory
) -> Iterator[str]:
    """The app behind one trusted proxy hop, so X-Forwarded-For sets the client's IP."""
    with run_server(tmp_path_factory, TRUSTED_PROXY_HOPS="1") as url:
        yield url


@local_only
async def test_bad_requests_cannot_block_a_clients_real_exchange(proxied_server: str):
    await _fresh_minute()
    base_url = proxied_server
    flow = await _new_flow(base_url)
    async with _browser(base_url) as http:
        code = await _code(http, base_url, flow)
    # Someone floods the public client_id with junk from their own address...
    for _ in range(TOKEN_FAILURES_PER_MINUTE + 5):
        await _exchange(base_url, flow, "junk", from_ip="203.0.113.9")
    blocked = await _exchange(base_url, flow, code, from_ip="203.0.113.9")
    _assert_error(blocked, 429, "rate_limited")
    # ...and the real client, elsewhere, still gets its token. The 429 did not spend the code.
    r = await _exchange(base_url, flow, code, from_ip="198.51.100.7")
    assert r.status_code == 200, r.text


@local_only
async def test_good_exchanges_do_not_count_as_failures(base_url: str):
    await _fresh_minute()
    flow = await _new_flow(base_url)
    async with _browser(base_url) as http:
        for _ in range(TOKEN_FAILURES_PER_MINUTE + 2):
            r = await _exchange(base_url, flow, await _code(http, base_url, flow))
            assert r.status_code == 200, r.text


@local_only
async def test_a_connector_token_stays_off_rest_without_its_binding_row(
    base_url: str, sessionmaker: async_sessionmaker[AsyncSession]
):
    flow = await _new_flow(base_url)
    async with _browser(base_url) as http:
        token = (await _exchange(base_url, flow, await _code(http, base_url, flow))).json()[
            "access_token"
        ]
        async with sessionmaker() as s:
            await s.execute(delete(OAuthToken))
            await s.commit()
        r = await http.get("/api/v1/profile", headers={"authorization": f"Bearer {token}"})
    assert r.status_code == 401
    assert await _mcp_status(base_url, token) == 200


async def _fresh_minute() -> None:
    """Rate limits count in fixed one-minute windows; start near the beginning of one."""
    if time.time() % 60 > 45:
        await asyncio.sleep(60 - time.time() % 60 + 0.5)


async def test_redirect_uri_must_match_exactly(base_url: str):
    meta = await _metadata(base_url)
    async with httpx.AsyncClient(timeout=30) as http:
        for bad in (
            "https://evil.example/api/mcp/auth_callback",
            "http://claude.ai/api/mcp/auth_callback",
            "https://claude.ai/api/mcp/auth_callback/",
            "https://claude.ai/api/mcp/auth_callback?x=1",
            "https://claude.ai.evil.example/api/mcp/auth_callback",
            "https://claude.ai/other",
            "http://192.168.1.5:8080/callback",
            "https://127.0.0.1/callback",
            "javascript:alert(1)",
        ):
            r = await http.post(
                meta["registration_endpoint"],
                json={"client_name": "x", "redirect_uris": [bad]},
            )
            _assert_error(r, 400, "invalid_redirect_uri")

    flow = await _new_flow(base_url)
    async with _browser(base_url) as browser:
        for other in (
            CLAUDE_CALLBACK + "/",
            CLAUDE_CALLBACK + "?next=https://evil.example",
            "https://evil.example/cb",
        ):
            r = await _authorize(browser, base_url, flow, redirect_uri=other)
            # Never sent to an address the client did not register; told on our own page.
            assert r.status_code == 400, (other, r.text)
            assert "location" not in r.headers
        missing = await _authorize(browser, base_url, flow, redirect_uri=None)
        assert missing.status_code == 400 and "location" not in missing.headers

        code = await _code(browser, base_url, flow)
        r = await _exchange(base_url, flow, code, redirect_uri=CLAUDE_CALLBACK + "/")
        _assert_error(r, 400, "invalid_grant")

        # Desktop and CLI clients: loopback, on whatever port they listen on today.
        loop = await _new_flow(base_url, "http://127.0.0.1/callback")
        on_port = Flow(loop.client_id, "http://127.0.0.1:53682/callback", *_pkce(), loop.state)
        code = await _code(browser, base_url, on_port)
        assert (await _exchange(base_url, on_port, code)).status_code == 200
        r = await _authorize(
            browser, base_url, on_port, redirect_uri="http://127.0.0.1:53682/other"
        )
        assert r.status_code == 400 and "location" not in r.headers
        r = await _authorize(
            browser, base_url, on_port, redirect_uri="http://localhost:53682/callback"
        )
        assert r.status_code == 400 and "location" not in r.headers
        local = await _new_flow(base_url, "http://localhost:3118/callback")
        info = await browser.get(
            f"/api/oauth/requests/{await _consent_request(browser, base_url, local)}"
        )
        assert info.json()["redirect_host"] == "localhost" and info.json()["loopback"] is True


async def test_eval_bearer_tokens_still_work(base_url: str, mint_token: MintToken, mcp: McpFactory):
    token = await mint_token(diet="veg", city="Bengaluru")
    async with mcp(token) as client:
        assert (await call(client, "get_profile"))["profile"]["diet"] == "veg"
    assert await _mcp_status(base_url, token) == 200


# --- consent ------------------------------------------------------------------------------------


async def test_consent_needs_a_session_and_an_explicit_json_approve(
    base_url: str, mint_token: MintToken
):
    flow = await _new_flow(base_url)
    async with _browser(base_url) as http:
        handle = await _consent_request(http, base_url, flow)
        # A GET never approves, whatever it is aimed at.
        assert (await http.get(f"/api/oauth/requests/{handle}/approve")).status_code == 405
        # A cross-site form cannot approve: JSON only, like every cookie mutation.
        form = await http.post(f"/api/oauth/requests/{handle}/approve", data={"x": "1"})
        assert form.status_code == 415
        async with httpx.AsyncClient(base_url=base_url, timeout=30) as stranger:
            assert (await stranger.get(f"/api/oauth/requests/{handle}")).status_code == 401
            assert (
                await stranger.post(f"/api/oauth/requests/{handle}/approve", json={})
            ).status_code == 401
            bearer = {"authorization": f"Bearer {await mint_token()}"}
            r = await stranger.post(
                f"/api/oauth/requests/{handle}/approve", json={}, headers=bearer
            )
            assert r.status_code == 401  # a token can never grant another token
        # Still pending after all of that; approving once works, twice does not.
        assert (await _approve(http, handle)).status_code == 200
        assert (await _approve(http, handle)).status_code == 404


async def test_consent_is_bound_to_the_browser_that_started_it(base_url: str):
    flow = await _new_flow(base_url)
    async with _browser(base_url) as starter:
        r = await _authorize(starter, base_url, flow)
        assert r.status_code == 302, r.text
        cookie = r.headers["set-cookie"].lower()
        assert cookie.startswith(f"{CONSENT_COOKIE}=") and "httponly" in cookie
        assert "samesite=lax" in cookie and "path=/api/oauth" in cookie
        assert "secure" not in cookie  # COOKIE_SECURE is false on this local http server
        handle = _query(r.headers["location"])["request"]

        # The attack: another signed-in user is sent the consent URL and approves it.
        async with _browser(base_url) as victim:
            info = await victim.get(f"/api/oauth/requests/{handle}")
            assert info.status_code == 403
            assert info.json()["error"]["code"] == "consent_mismatch"
            for answer in ("approve", "deny"):
                r = await victim.post(f"/api/oauth/requests/{handle}/{answer}", json={})
                assert r.status_code == 403, r.text
                assert r.json()["error"]["code"] == "consent_mismatch"

        # Untouched by those refusals: the browser that started it answers it, once.
        assert (await starter.get(f"/api/oauth/requests/{handle}")).status_code == 200
        r = await _approve(starter, handle)
        assert r.status_code == 200, r.text
        cleared = r.headers["set-cookie"].lower()
        assert cleared.startswith(f"{CONSENT_COOKIE}=") and "max-age=0" in cleared
        assert CONSENT_COOKIE not in starter.cookies
        assert (await _approve(starter, handle)).status_code == 404


async def test_the_user_can_say_no(base_url: str):
    flow = await _new_flow(base_url)
    async with _browser(base_url) as http:
        handle = await _consent_request(http, base_url, flow)
        r = await http.post(f"/api/oauth/requests/{handle}/deny", json={})
        assert r.status_code == 200, r.text
        back = _query(r.json()["redirect_to"])
        assert back == {"error": "access_denied", "state": flow.state}
        assert (await _approve(http, handle)).status_code == 404


async def test_unknown_clients_are_told_on_our_page(base_url: str):
    flow = await _new_flow(base_url)
    async with _browser(base_url) as http:
        r = await _authorize(http, base_url, flow, client_id="cli_unknown")
        assert r.status_code == 400 and "location" not in r.headers
        r = await _authorize(http, base_url, flow, response_type="token")
        assert r.status_code == 302
        assert _query(r.headers["location"])["error"] == "unsupported_response_type"


# --- tokens -------------------------------------------------------------------------------------


async def test_resource_is_bound_to_the_mcp_endpoint(base_url: str):
    flow = await _new_flow(base_url)
    async with _browser(base_url) as http:
        for resource in ("https://evil.example/mcp", f"{base_url}/api", f"{base_url}/mcp/"):
            r = await _authorize(http, base_url, flow, resource=resource)
            assert r.status_code == 302
            assert _query(r.headers["location"])["error"] == "invalid_target", resource
        code = await _code(http, base_url, flow)
        r = await _exchange(base_url, flow, code, resource="https://evil.example/mcp")
        _assert_error(r, 400, "invalid_target")
        # No resource at all binds the token to /mcp anyway.
        token = (
            await _exchange(base_url, flow, await _code(http, base_url, flow), resource=None)
        ).json()["access_token"]
        assert await _mcp_status(base_url, token) == 200
        # ...and only to /mcp: the REST API refuses it.
        r = await http.get("/api/v1/profile", headers={"authorization": f"Bearer {token}"})
        assert r.status_code == 401


async def test_connector_tokens_show_in_settings_and_can_be_revoked(base_url: str):
    flow = await _new_flow(base_url)
    async with _browser(base_url) as http:
        token = (await _exchange(base_url, flow, await _code(http, base_url, flow))).json()[
            "access_token"
        ]
        assert await _mcp_status(base_url, token) == 200
        listed = (await http.get("/api/v1/tokens")).json()["tokens"]
        assert len(listed) == 1 and "Claude" in listed[0]["label"]
        assert listed[0]["expires_at"] is not None
        r = await http.delete(
            f"/api/v1/tokens/{listed[0]['id']}", headers={"x-requested-with": "fetch"}
        )
        assert r.status_code == 200, r.text
    assert await _mcp_status(base_url, token) == 401


@local_only
async def test_access_tokens_are_stored_hashed_and_last_30_days(
    base_url: str, sessionmaker: async_sessionmaker[AsyncSession]
):
    flow = await _new_flow(base_url)
    async with _browser(base_url) as http:
        before = datetime.now(UTC)
        token = (await _exchange(base_url, flow, await _code(http, base_url, flow))).json()[
            "access_token"
        ]
    async with sessionmaker() as s:
        row = (await s.scalars(select(ApiToken))).one()
        link = (await s.scalars(select(OAuthToken))).one()
    assert row.token_hash == hash_token(token)
    assert row.expires_at is not None
    assert (
        timedelta(days=30) - timedelta(minutes=1)
        < row.expires_at - before
        < timedelta(days=30, minutes=1)
    )
    assert link.api_token_id == row.id and link.client_id == flow.client_id
    assert link.resource == f"{base_url}/mcp"


@local_only
async def test_registration_is_rate_limited(base_url: str):
    await _fresh_minute()
    meta = await _metadata(base_url)
    body = {"client_name": "x", "redirect_uris": [CLAUDE_CALLBACK]}
    async with httpx.AsyncClient(timeout=30) as http:
        codes = [
            (await http.post(meta["registration_endpoint"], json=body)).status_code
            for _ in range(REGISTER_RATE_PER_MINUTE + 1)
        ]
    assert codes == [201] * REGISTER_RATE_PER_MINUTE + [429]


async def test_registration_answers_rfc_7591(base_url: str):
    meta = await _metadata(base_url)
    async with httpx.AsyncClient(timeout=30) as http:
        # A client asking for a secret is registered as a public client instead (PKCE only).
        r = await http.post(
            meta["registration_endpoint"],
            json={
                "client_name": "Inspector",
                "redirect_uris": ["http://localhost:6274/oauth/callback"],
                "token_endpoint_auth_method": "client_secret_post",
            },
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["token_endpoint_auth_method"] == "none" and "client_secret" not in body
        assert body["redirect_uris"] == ["http://localhost:6274/oauth/callback"]
        assert body["grant_types"] == ["authorization_code"]
        for bad in (
            {"redirect_uris": []},
            {"redirect_uris": CLAUDE_CALLBACK},
            {"redirect_uris": [CLAUDE_CALLBACK], "grant_types": ["client_credentials"]},
            {"redirect_uris": [CLAUDE_CALLBACK], "response_types": ["token"]},
            {"redirect_uris": [CLAUDE_CALLBACK], "client_name": "x" * 500},
        ):
            r = await http.post(meta["registration_endpoint"], json=bad)
            assert r.status_code == 400, (bad, r.text)
        r = await http.post(meta["registration_endpoint"], data={"redirect_uris": CLAUDE_CALLBACK})
        assert r.status_code == 415


# --- "Can place orders" on the consent page -----------------------------------------------------


async def test_the_consent_page_can_withhold_ordering(base_url: str, mcp: McpFactory):
    async with _browser(base_url) as http:
        for body, can_order in (({"can_order": False}, False), ({}, True)):
            flow = await _new_flow(base_url)
            handle = await _consent_request(http, base_url, flow)
            r = await http.post(f"/api/oauth/requests/{handle}/approve", json=body)
            assert r.status_code == 200, r.text
            code = _query(r.json()["redirect_to"])["code"]
            token = (await _exchange(base_url, flow, code)).json()["access_token"]
            async with mcp(token) as c:
                assert (await call(c, "view_cart"))["ok"] is True
                refused = await call(c, "place_order", confirmation_id="cnf_none")
            expected = "confirmation_invalid" if can_order else "token_cannot_order"
            assert refused["error"]["code"] == expected
        listed = (await http.get("/api/v1/tokens")).json()["tokens"]
        assert sorted(t["can_order"] for t in listed) == [False, True]


async def test_an_unclear_choice_is_refused_and_can_be_made_again(base_url: str):
    async with _browser(base_url) as http:
        flow = await _new_flow(base_url)
        handle = await _consent_request(http, base_url, flow)
        for bad in ("false", 0, None):
            r = await http.post(f"/api/oauth/requests/{handle}/approve", json={"can_order": bad})
            assert r.status_code == 400, bad
        assert (await _approve(http, handle)).status_code == 200  # the request was not used up
