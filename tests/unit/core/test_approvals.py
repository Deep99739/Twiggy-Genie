"""How an order was approved, tokens that cannot order, and approval on the website."""

from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import CommittedPreview, MakeUser
from tests.support import Clock, catalog_patch, count_orders
from twiggy.core.approvals import approve_quote, get_approval
from twiggy.core.cart import add_to_cart
from twiggy.core.constants import CONFIRMATION_TTL_SECONDS
from twiggy.core.errors import DomainError
from twiggy.core.orders import place_order, track_order
from twiggy.core.quotes import approval_url, preview_order
from twiggy.core.tokens import Bearer, mint_api_token, mint_internal_token, verify_bearer
from twiggy.core.types import ApprovedBy, Ctx, Via
from twiggy.core.users import create_eval_user, set_agent_spend_limit, set_approve_on_site
from twiggy.db.models import AuditEvent, Order, Quote
from twiggy.mcp.tools import ORDERING_TOOLS, TOOLS, run_tool


async def _place_error(ctx: Ctx, confirmation_id: str, ack: int | None = None) -> DomainError:
    with pytest.raises(DomainError) as e:
        await place_order(ctx, confirmation_id=confirmation_id, acknowledged_total=ack)
    return e.value


# --- how the yes reached us ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("via", "form_confirmed", "on_site", "expected"),
    [
        ("web", False, False, "web"),
        ("genie", False, False, "genie"),
        ("agent", False, False, "assistant"),
        ("agent", True, False, "form"),
        ("agent", False, True, "site"),
        ("agent", True, True, "site"),
        ("web", True, True, "web"),  # where it was placed from comes first
    ],
)
async def test_approved_by(
    veg: Ctx, via: Via, form_confirmed: bool, on_site: bool, expected: ApprovedBy
):
    await add_to_cart(veg, dish_id="D0001")
    ctx = replace(veg, via=via)
    cid = (await preview_order(ctx)).confirmation_id
    if on_site:
        await approve_quote(ctx, cid)
    placed = await place_order(ctx, confirmation_id=cid, form_confirmed=form_confirmed)
    assert placed.order.approved_by == expected
    # A replay, and any later reading, says how it was first approved.
    replay = await place_order(replace(veg, via="web"), confirmation_id=cid)
    assert replay.already_placed and replay.order.approved_by == expected
    assert (await track_order(veg, order_id=placed.order.order_id)).order.approved_by == expected


async def test_an_order_from_before_the_record_says_nothing(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    placed = await place_order(veg, confirmation_id=(await preview_order(veg)).confirmation_id)
    await db.execute(update(Order).values(approved_by=None))
    db.expire_all()
    assert (await track_order(veg, order_id=placed.order.order_id)).order.approved_by is None


# --- approve on Twiggy --------------------------------------------------------------------------


async def test_nothing_changes_while_it_is_off(veg: Ctx):
    await add_to_cart(veg, dish_id="D0001")
    preview = await preview_order(veg)
    assert "approve" not in preview.next_step
    assert (await place_order(veg, confirmation_id=preview.confirmation_id)).already_placed is False


async def test_turning_it_on_covers_a_preview_already_shown(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    cid = (await preview_order(veg)).confirmation_id
    assert (await set_approve_on_site(veg, True)).approve_on_site is True
    error = await _place_error(veg, cid)
    assert error.code == "approval_required" and error.severity == "requires_buyer_input"
    assert error.details is not None and error.details["approval_url"] == approval_url(cid)
    assert approval_url(cid) in error.message
    assert error.persist is False and await count_orders(db) == 0


async def test_every_other_check_comes_first(make_user: MakeUser, db: AsyncSession, clock: Clock):
    ctx = await make_user(diet="veg", allergens=["peanut"], budget=300)
    await set_approve_on_site(ctx, True)
    assert (await _place_error(ctx, "cnf_unknown")).code == "confirmation_invalid"
    await add_to_cart(ctx, dish_id="D0001")
    old = (await preview_order(ctx)).confirmation_id
    cid = (await preview_order(ctx)).confirmation_id
    assert (await _place_error(ctx, old)).code == "confirmation_superseded"
    async with catalog_patch(db, "R001", is_open=False):
        assert (await _place_error(ctx, cid)).code == "restaurant_closed"
    assert (await _place_error(ctx, cid)).code == "budget_ack_required"
    assert (await _place_error(ctx, cid, ack=1)).code == "budget_ack_mismatch"
    assert (await _place_error(ctx, cid, ack=343)).code == "approval_required"
    clock.advance(CONFIRMATION_TTL_SECONDS + 1)
    assert (await _place_error(ctx, cid, ack=343)).code == "confirmation_expired"


async def test_a_limit_lowered_after_the_approval_still_holds(veg: Ctx):
    await set_approve_on_site(veg, True)
    await add_to_cart(veg, dish_id="D0001")
    cid = (await preview_order(veg)).confirmation_id
    await approve_quote(veg, cid)
    await set_agent_spend_limit(veg, 300)
    assert (await _place_error(veg, cid)).code == "confirmation_superseded"
    with pytest.raises(DomainError) as e:
        await get_approval(veg, cid)
    assert e.value.code == "confirmation_superseded"


async def test_what_could_not_be_placed_cannot_be_approved(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    cid = (await preview_order(veg)).confirmation_id
    async with catalog_patch(db, "R001", is_open=False):
        with pytest.raises(DomainError) as e:
            await approve_quote(veg, cid)
    assert e.value.code == "restaurant_closed"
    assert await db.scalar(select(Quote.approved_at).where(Quote.id == cid)) is None


async def test_approving_twice_keeps_the_first_time(veg: Ctx, db: AsyncSession, clock: Clock):
    await add_to_cart(veg, dish_id="D0001")
    cid = (await preview_order(veg)).confirmation_id
    assert (await get_approval(veg, cid)).approval.state == "waiting"
    first = clock.now()
    assert (await approve_quote(veg, cid)).approval.state == "approved"
    clock.advance(5)
    assert (await approve_quote(veg, cid)).approval.state == "approved"
    assert await db.scalar(select(Quote.approved_at).where(Quote.id == cid)) == first


async def test_the_page_shows_what_the_preview_showed(make_user: MakeUser, db: AsyncSession):
    ctx = await make_user(diet="veg", allergens=["peanut", "kiwi"])  # menus list no kiwi
    await add_to_cart(ctx, dish_id="D0001")
    preview = await preview_order(ctx)
    shown = await get_approval(ctx, preview.confirmation_id)
    assert shown.approval.order_preview == preview.order_preview
    assert shown.approval.expires_at == preview.expires_at
    assert shown.messages == preview.messages and shown.messages


async def test_another_users_id_is_unknown(veg: Ctx, make_user: MakeUser):
    await add_to_cart(veg, dish_id="D0001")
    cid = (await preview_order(veg)).confirmation_id
    other = await make_user(diet="veg")
    answers: list[tuple[str, str]] = []
    for wanted in (cid, "cnf_unknown"):
        for ask in (get_approval, approve_quote):
            with pytest.raises(DomainError) as e:
                await ask(other, wanted)
            answers.append((e.value.code, e.value.message))
    assert len(set(answers)) == 1 and answers[0][0] == "not_found"
    assert (await get_approval(veg, cid)).approval.state == "waiting"


@pytest.mark.parametrize("bad", [None, "true", 1, 0, []])
async def test_the_setting_is_strictly_true_or_false(veg: Ctx, bad: object):
    with pytest.raises(DomainError) as e:
        await set_approve_on_site(veg, bad)
    assert e.value.code == "invalid_input"


# --- tokens that cannot order -------------------------------------------------------------------


async def test_a_token_carries_whether_it_can_order(
    db: AsyncSession, clock: Clock, internal_secret: str
):
    user = await create_eval_user(db, {}, clock.now())
    now, uid = clock.now(), user.user_id
    barred = await mint_api_token(db, uid, "personal", "reader", now, can_order=False)
    normal = await mint_api_token(db, uid, "personal", "cli", now)
    assert await verify_bearer(db, barred, now) == Bearer(uid, can_order=False)
    for token in (normal, user.token, mint_internal_token(uid, now)):
        assert await verify_bearer(db, token, now) == Bearer(uid, can_order=True)
    with pytest.raises(ValueError):
        await mint_api_token(db, uid, "eval", "e", now, ttl=timedelta(days=1), can_order=False)


async def test_run_tool_refuses_only_the_ordering_tools(
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    committed_preview: CommittedPreview,
):
    inputs = {"confirmation_id": committed_preview.confirmation_id, "order_id": "ord_x"}
    codes: dict[str, str | None] = {}
    for tool in TOOLS:
        raw = {k: v for k, v in inputs.items() if k in tool.input.model_fields}
        envelope = await run_tool(
            sessionmaker, committed_preview.user_id, tool.name, raw, clock.now, can_order=False
        )
        codes[tool.name] = (envelope.get("error") or {}).get("code")
    assert {n for n, c in codes.items() if c == "token_cannot_order"} == ORDERING_TOOLS
    assert {"place_order", "cancel_order"} == ORDERING_TOOLS
    async with sessionmaker() as s:
        assert await count_orders(s) == 0
        outcome = await s.scalar(select(AuditEvent.outcome).where(AuditEvent.tool == "place_order"))
    assert outcome == "blocked"
