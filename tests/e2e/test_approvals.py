"""Who may place an order, and how we know the user agreed, end to end over HTTP and MCP.

Every order records how the user's yes reached us (`approved_by`). A token can be made that
does everything but place and cancel orders. And a user can ask to approve assistants' orders
on the Twiggy website: place_order then waits for their yes to that one preview, given from a
signed-in browser. With neither choice made, everything works as it did.
"""

import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastmcp import Client
from fastmcp.client.elicitation import ElicitResult
from fastmcp.client.transports import StreamableHttpTransport
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.e2e.conftest import McpFactory, MintInternal, call, local_only, sign_up
from twiggy.db.models import AuditEvent, Quote
from twiggy.mcp.elicit import CONFIRM_FIELD

DOSA = "D0001"  # Mysore Masala Dosa, ₹343 delivered, R001 Bengaluru (open)
TOTAL = 343


def _bearer(token: str) -> dict[str, str]:
    return {"authorization": f"Bearer {token}"}


@asynccontextmanager
async def _browser(base_url: str) -> AsyncIterator[httpx.AsyncClient]:
    """A signed-in browser tab: a client holding a fresh account's session cookie."""
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        email = f"approve-{secrets.token_hex(6)}@example.in"
        r = await sign_up(http, {"email": email, "password": "longenough", "name": "A"})
        assert r.status_code == 200, r.text
        yield http


async def _token(http: httpx.AsyncClient, **body: Any) -> str:
    r = await http.post("/api/v1/tokens", json={"label": "Claude", **body})
    assert r.status_code == 200, r.text
    return r.json()["token"]


async def _user_id(http: httpx.AsyncClient) -> str:
    r = await http.get("/api/auth/me")
    assert r.status_code == 200, r.text
    return r.json()["user_id"]


async def _edit(http: httpx.AsyncClient, **fields: Any) -> None:
    r = await http.patch("/api/v1/profile", json=fields)
    assert r.status_code == 200, r.text


async def _preview(c: Client[StreamableHttpTransport]) -> dict[str, Any]:
    assert (await call(c, "add_to_cart", dish_id=DOSA))["ok"] is True
    preview = await call(c, "preview_order")
    assert preview["ok"] is True, preview
    return preview


async def _orders(c: Client[StreamableHttpTransport]) -> list[dict[str, Any]]:
    return (await call(c, "list_orders"))["orders"]


async def _approve(http: httpx.AsyncClient, confirmation_id: str) -> httpx.Response:
    return await http.post(f"/api/v1/approvals/{confirmation_id}", json={})


@asynccontextmanager
async def _ticking_client(
    base_url: str, token: str, prompts: list[str], *, confirm: bool = True
) -> AsyncIterator[Client[StreamableHttpTransport]]:
    """A client that asks its user with a form; the user answers `confirm`."""

    async def handler(message: str, *_: Any) -> ElicitResult[Any]:
        prompts.append(message)
        return ElicitResult(action="accept", content={CONFIRM_FIELD: confirm})

    transport = StreamableHttpTransport(f"{base_url}/mcp", auth=token)
    async with Client(transport, timeout=30, elicitation_handler=handler) as client:
        yield client


# --- how the yes reached us ---------------------------------------------------------------------


async def test_an_order_from_the_website_is_the_users_own(base_url: str):
    async with _browser(base_url) as http:
        await http.post("/api/v1/cart/items", json={"dish_id": DOSA})
        cid = (await http.post("/api/v1/orders/preview", json={})).json()["confirmation_id"]
        placed = await http.post("/api/v1/orders", json={"confirmation_id": cid})
        assert placed.status_code == 200, placed.text
        assert placed.json()["order"]["approved_by"] == "web"
        order_id = placed.json()["order"]["order_id"]
        shown = (await http.get(f"/api/v1/orders/{order_id}")).json()
        assert shown["order"]["approved_by"] == "web"


async def test_an_assistants_word_is_recorded_as_only_that(base_url: str, mcp: McpFactory):
    async with _browser(base_url) as http:
        token = await _token(http)
        async with mcp(token) as c:
            cid = (await _preview(c))["confirmation_id"]
            placed = await call(c, "place_order", confirmation_id=cid)
            assert placed["order"]["approved_by"] == "assistant"
            # A replay from anywhere keeps the first answer.
            again = await http.post("/api/v1/orders", json={"confirmation_id": cid})
            assert again.json()["already_placed"] is True
            assert again.json()["order"]["approved_by"] == "assistant"


async def test_a_bearer_call_to_the_rest_api_is_an_assistant(base_url: str):
    async with _browser(base_url) as http:
        token = await _token(http)
    async with httpx.AsyncClient(base_url=base_url, timeout=30, headers=_bearer(token)) as agent:
        await agent.post("/api/v1/cart/items", json={"dish_id": DOSA})
        cid = (await agent.post("/api/v1/orders/preview", json={})).json()["confirmation_id"]
        placed = await agent.post("/api/v1/orders", json={"confirmation_id": cid})
        assert placed.json()["order"]["approved_by"] == "assistant"


async def test_a_ticked_form_is_recorded_as_the_form(base_url: str):
    async with _browser(base_url) as http:
        token = await _token(http)
    prompts: list[str] = []
    async with _ticking_client(base_url, token, prompts) as c:
        cid = (await _preview(c))["confirmation_id"]
        placed = await call(c, "place_order", confirmation_id=cid)
        assert placed["ok"] is True, placed
        assert placed["order"]["approved_by"] == "form"
    assert len(prompts) == 1


async def test_genies_orders_are_recorded_as_genies(
    base_url: str, mcp: McpFactory, mint_internal: MintInternal
):
    async with _browser(base_url) as http:
        await _edit(http, approve_on_site=True)  # which Genie is not subject to
        user_id = await _user_id(http)
        async with mcp(mint_internal(user_id, datetime.now(UTC))) as genie:
            preview = await _preview(genie)
            assert "/approve/" not in preview["next_step"]
            placed = await call(genie, "place_order", confirmation_id=preview["confirmation_id"])
            assert placed["ok"] is True, placed
            assert placed["order"]["approved_by"] == "genie"


async def test_a_caller_cannot_say_how_the_order_was_approved(base_url: str, mcp: McpFactory):
    """Whatever extra a model or program sends, it changes neither the rule nor the record."""
    claims = {"approved_by": "site", "form_confirmed": True, "approved": True, "via": "web"}
    async with _browser(base_url) as http:
        token = await _token(http)
        await _edit(http, approve_on_site=True)
        async with mcp(token) as c:
            cid = (await _preview(c))["confirmation_id"]
            refused = await call(c, "place_order", confirmation_id=cid, **claims)
            assert refused["error"]["code"] == "approval_required"
            async with httpx.AsyncClient(base_url=base_url, timeout=30) as agent:
                body = {"confirmation_id": cid, **claims}
                r = await agent.post("/api/v1/orders", json=body, headers=_bearer(token))
                assert r.json()["ok"] is False
            await _edit(http, approve_on_site=False)
            placed = await call(c, "place_order", confirmation_id=cid, **claims)
            assert placed["order"]["approved_by"] == "assistant"


# --- tokens that cannot place orders ------------------------------------------------------------


async def test_a_token_that_cannot_order_does_everything_else(base_url: str, mcp: McpFactory):
    async with _browser(base_url) as http:
        token = await _token(http, can_order=False)
        async with mcp(token) as c:
            preview = await _preview(c)
            refused = await call(c, "place_order", confirmation_id=preview["confirmation_id"])
            assert refused["ok"] is False
            assert refused["error"]["code"] == "token_cannot_order"
            assert refused["error"]["severity"] == "requires_buyer_input"
            assert "Twiggy website" in refused["error"]["message"]
            assert "Settings" in refused["error"]["message"]
            assert await _orders(c) == []

            # The user finishes on the website with the very same preview.
            done = await http.post(
                "/api/v1/orders", json={"confirmation_id": preview["confirmation_id"]}
            )
            assert done.status_code == 200, done.text
            order_id = done.json()["order"]["order_id"]
            assert (await call(c, "track_order", order_id=order_id))["ok"] is True
            cancel = await call(c, "cancel_order", order_id=order_id)
            assert cancel["error"]["code"] == "token_cannot_order"
            assert (await call(c, "track_order", order_id=order_id))["order"]["cancellable"]


async def test_the_rest_api_refuses_the_same_token_the_same_way(base_url: str):
    async with _browser(base_url) as http:
        token = await _token(http, can_order=False)
    async with httpx.AsyncClient(base_url=base_url, timeout=30, headers=_bearer(token)) as agent:
        await agent.post("/api/v1/cart/items", json={"dish_id": DOSA})
        cid = (await agent.post("/api/v1/orders/preview", json={})).json()["confirmation_id"]
        placed = await agent.post("/api/v1/orders", json={"confirmation_id": cid})
        assert placed.status_code == 409
        assert placed.json()["error"]["code"] == "token_cannot_order"
        cancel = await agent.post("/api/v1/orders/ord_any/cancel", json={})
        assert cancel.json()["error"]["code"] == "token_cannot_order"
        assert (await agent.get("/api/v1/orders")).json()["orders"] == []


async def test_a_token_that_cannot_order_cannot_ask_genie_to(base_url: str):
    """Genie orders on a typed yes, with its own token: that must not be a way around."""
    async with _browser(base_url) as http:
        barred, normal = await _token(http, can_order=False), await _token(http)
        async with httpx.AsyncClient(base_url=base_url, timeout=30) as agent:
            r = await agent.post("/api/chat", json={"message": "yes"}, headers=_bearer(barred))
            assert r.status_code == 403
            assert r.json()["error"]["code"] == "token_cannot_order"
            assert (await agent.get("/api/chat", headers=_bearer(barred))).status_code == 200
            # Nor may any token, once the user approves assistants' orders on Twiggy.
            await _edit(http, approve_on_site=True)
            r = await agent.post("/api/chat", json={"message": "yes"}, headers=_bearer(normal))
            assert r.status_code == 403
            assert r.json()["error"]["code"] == "approval_required"


async def test_the_token_list_says_which_tokens_cannot_order(base_url: str):
    async with _browser(base_url) as http:
        await _token(http)
        await _token(http, label="Reader", can_order=False)
        listed = (await http.get("/api/v1/tokens")).json()["tokens"]
        assert {t["label"]: t["can_order"] for t in listed} == {"Claude": True, "Reader": False}
        for bad in ("false", 0, None):
            r = await http.post("/api/v1/tokens", json={"label": "x", "can_order": bad})
            assert r.status_code == 400, bad
        assert len((await http.get("/api/v1/tokens")).json()["tokens"]) == 2


@local_only
async def test_the_refusal_is_audited_and_listed_as_blocked(
    base_url: str, mcp: McpFactory, sessionmaker: async_sessionmaker[AsyncSession]
):
    async with _browser(base_url) as http:
        token = await _token(http, can_order=False)
        async with mcp(token) as c:
            await call(c, "place_order", confirmation_id="cnf_any")
        async with sessionmaker() as s:
            rows = (
                await s.scalars(select(AuditEvent).where(AuditEvent.tool == "place_order"))
            ).all()
            assert [r.outcome for r in rows] == ["blocked"]
        assert "token cannot place" in (await http.get("/api/v1/safety")).text


# --- approve on Twiggy --------------------------------------------------------------------------


async def test_only_the_user_can_turn_it_on_or_off(base_url: str, mcp: McpFactory):
    async with _browser(base_url) as http:
        token = await _token(http)
        assert (await http.get("/api/v1/profile")).json()["profile"]["approve_on_site"] is False
        await _edit(http, approve_on_site=True)
        for bad in ("false", 0, None):
            r = await http.patch("/api/v1/profile", json={"approve_on_site": bad})
            assert r.status_code == 400, bad
        r = await http.patch(
            "/api/v1/profile", json={"approve_on_site": False}, headers=_bearer(token)
        )
        assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden_field"
        async with mcp(token) as c:
            assert (await call(c, "get_profile"))["profile"]["approve_on_site"] is True


async def test_an_assistants_order_waits_for_the_users_approval(base_url: str, mcp: McpFactory):
    async with _browser(base_url) as http:
        await _edit(http, approve_on_site=True)
        async with mcp(await _token(http)) as c:
            preview = await _preview(c)
            cid = preview["confirmation_id"]
            page = f"{base_url}/approve/{cid}"
            assert page in preview["next_step"]

            refused = await call(c, "place_order", confirmation_id=cid)
            error = refused["error"]
            assert error["code"] == "approval_required"
            assert error["severity"] == "requires_buyer_input"
            assert page in error["message"] and error["details"]["approval_url"] == page
            assert await _orders(c) == []

            seen = await http.get(f"/api/v1/approvals/{cid}")
            assert seen.status_code == 200, seen.text
            approval = seen.json()["approval"]
            assert approval["state"] == "waiting" and approval["order_id"] is None
            assert approval["order_preview"] == preview["order_preview"]
            # Looking is not approving.
            still = await call(c, "place_order", confirmation_id=cid)
            assert still["error"]["code"] == "approval_required"

            for _ in range(2):  # a second click changes nothing
                yes = await _approve(http, cid)
                assert yes.status_code == 200, yes.text
                assert yes.json()["approval"]["state"] == "approved"
            assert await _orders(c) == []  # approving orders nothing by itself

            placed = await call(c, "place_order", confirmation_id=cid)
            assert placed["ok"] is True, placed
            assert placed["order"]["approved_by"] == "site"
            order_id = placed["order"]["order_id"]

        after = (await http.get(f"/api/v1/approvals/{cid}")).json()["approval"]
        assert after["state"] == "ordered" and after["order_id"] == order_id


async def test_an_approval_belongs_to_one_preview(base_url: str, mcp: McpFactory):
    async with _browser(base_url) as http:
        await _edit(http, approve_on_site=True)
        async with mcp(await _token(http)) as c:
            first = (await _preview(c))["confirmation_id"]
            assert (await _approve(http, first)).status_code == 200
            await call(c, "add_to_cart", dish_id=DOSA)  # now it is not what they approved
            stale = await call(c, "place_order", confirmation_id=first)
            assert stale["error"]["code"] == "quote_stale"
            assert (await _approve(http, first)).json()["error"]["code"] == "quote_stale"

            second = (await call(c, "preview_order"))["confirmation_id"]
            old = await http.get(f"/api/v1/approvals/{first}")
            assert old.json()["error"]["code"] == "confirmation_superseded"
            refused = await call(c, "place_order", confirmation_id=second)
            assert refused["error"]["code"] == "approval_required"
            assert await _orders(c) == []


async def test_a_large_total_is_acknowledged_first_then_approved(base_url: str, mcp: McpFactory):
    async with _browser(base_url) as http:
        await _edit(http, approve_on_site=True, budget=300)
        async with mcp(await _token(http)) as c:
            cid = (await _preview(c))["confirmation_id"]
            first = await call(c, "place_order", confirmation_id=cid)
            assert first["error"]["code"] == "budget_ack_required"
            second = await call(c, "place_order", confirmation_id=cid, acknowledged_total=TOTAL)
            assert second["error"]["code"] == "approval_required"
            assert f"acknowledged_total={TOTAL}" in second["error"]["message"]
            assert (await _approve(http, cid)).status_code == 200
            # The approval does not stand in for the acknowledgment.
            bare = await call(c, "place_order", confirmation_id=cid)
            assert bare["error"]["code"] in {"budget_ack_required", "budget_ack_mismatch"}
            placed = await call(c, "place_order", confirmation_id=cid, acknowledged_total=TOTAL)
            assert placed["ok"] is True, placed
            assert placed["order"]["approved_by"] == "site"


async def test_the_clients_form_does_not_replace_the_approval_page(base_url: str):
    async with _browser(base_url) as http:
        await _edit(http, approve_on_site=True)
        prompts: list[str] = []
        async with _ticking_client(base_url, await _token(http), prompts) as c:
            cid = (await _preview(c))["confirmation_id"]
            refused = await call(c, "place_order", confirmation_id=cid)
            assert refused["error"]["code"] == "approval_required"
            assert (await _approve(http, cid)).status_code == 200
            placed = await call(c, "place_order", confirmation_id=cid)
            assert placed["ok"] is True, placed
            assert placed["order"]["approved_by"] == "site"
        assert prompts == []  # they had just said yes on Twiggy; no second question


async def test_the_website_itself_is_not_asked_to_approve(base_url: str):
    async with _browser(base_url) as http:
        await _edit(http, approve_on_site=True)
        await http.post("/api/v1/cart/items", json={"dish_id": DOSA})
        preview = (await http.post("/api/v1/orders/preview", json={})).json()
        assert "/approve/" not in preview["next_step"]
        placed = await http.post(
            "/api/v1/orders", json={"confirmation_id": preview["confirmation_id"]}
        )
        assert placed.json()["order"]["approved_by"] == "web"


async def test_only_the_signed_in_owner_can_see_or_approve(base_url: str, mcp: McpFactory):
    async with _browser(base_url) as owner, _browser(base_url) as other:
        await _edit(owner, approve_on_site=True)
        token = await _token(owner)
        async with mcp(token) as c:
            cid = (await _preview(c))["confirmation_id"]
            theirs, unknown = f"/api/v1/approvals/{cid}", "/api/v1/approvals/cnf_unknown"
            # Someone else's id answers exactly as one that never existed.
            for a, b in (
                (await other.get(theirs), await other.get(unknown)),
                (await other.post(theirs, json={}), await other.post(unknown, json={})),
            ):
                assert a.status_code == b.status_code == 404
                assert a.json() == b.json()
            async with httpx.AsyncClient(base_url=base_url, timeout=30) as nobody:
                assert (await nobody.get(theirs)).status_code == 401
                assert (await nobody.post(theirs, json={})).status_code == 401
                # The assistant's own token cannot approve, or even read, the page.
                assert (await nobody.get(theirs, headers=_bearer(token))).status_code == 401
                r = await nobody.post(theirs, json={}, headers=_bearer(token))
                assert r.status_code == 401
            # Not a form another site could submit, and not with a token on the side.
            form = await owner.post(theirs, data={"a": "b"})
            assert form.status_code in {400, 403, 415}
            assert (await owner.post(theirs, json={}, headers=_bearer(token))).status_code == 401
            refused = await call(c, "place_order", confirmation_id=cid)
            assert refused["error"]["code"] == "approval_required"


@local_only
@pytest.mark.parametrize("approved", [False, True])
async def test_an_expired_preview_cannot_be_approved_or_placed(
    base_url: str,
    mcp: McpFactory,
    sessionmaker: async_sessionmaker[AsyncSession],
    approved: bool,
):
    async with _browser(base_url) as http:
        await _edit(http, approve_on_site=True)
        async with mcp(await _token(http)) as c:
            cid = (await _preview(c))["confirmation_id"]
            if approved:
                assert (await _approve(http, cid)).status_code == 200
            async with sessionmaker() as s:
                past = datetime.now(UTC) - timedelta(seconds=1)
                await s.execute(update(Quote).where(Quote.id == cid).values(expires_at=past))
                await s.commit()
            for r in (await http.get(f"/api/v1/approvals/{cid}"), await _approve(http, cid)):
                assert r.status_code == 409
                assert r.json()["error"]["code"] == "confirmation_expired"
            refused = await call(c, "place_order", confirmation_id=cid)
            assert refused["error"]["code"] == "confirmation_expired"
            assert await _orders(c) == []
