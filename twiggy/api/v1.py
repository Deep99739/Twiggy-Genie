"""/api/v1: the REST commerce API over the same tool registry `/mcp` serves.

Each commerce route runs one registry tool through `run_tool`, so REST and MCP share the
validation, the policy, the transaction and the audit row, and one user's cart and orders
are the same whichever door they came through. The body is always the tool envelope; only
the HTTP status is added (`status_for`). Profile edits and addresses, which are not tools,
run the core service directly and answer in the same envelope.

Personal tokens (`/api/v1/tokens`) accept only the session cookie: a token can never mint,
list or revoke tokens. Likewise the agent spend limit (`agent_spend_limit` in a profile
edit) and "approve on Twiggy" (`approve_on_site`) are set only with the session cookie; a
bearer token that sends one is refused whole with 403 `forbidden_field`, so an agent can never
raise its own ceiling or excuse itself from the user's approval. `/api/v1/approvals`, where the
user gives that approval, takes only the session cookie too. The food rules (diet, allergens,
budget) a token can make stricter and not looser: they are what holds the agent that has it.
"""

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from twiggy.api.deps import (
    ApiError,
    ClockDep,
    SessionDep,
    SessionUserDep,
    UserDep,
    auth_method,
    may_order,
    read_json,
    request_sessionmaker,
)
from twiggy.core.accounts import (
    add_web_address,
    list_personal_tokens,
    mint_personal_token,
    revoke_personal_token,
    update_web_address,
    update_web_profile,
    update_web_profile_with_token,
)
from twiggy.core.approvals import Approval, approve_quote, get_approval
from twiggy.core.errors import DomainError
from twiggy.core.live import notify
from twiggy.core.safety import BlockedAttempt, FlaggedRestaurant, SafetyTotals, safety_report
from twiggy.core.types import AddressView, Ctx, Message, Profile
from twiggy.core.users import list_addresses, set_agent_spend_limit, set_approve_on_site
from twiggy.mcp.envelope import Envelope, dump, fail, fail_internal, ok
from twiggy.mcp.tools import TOOLS_BY_NAME, run_tool

router = APIRouter(prefix="/api/v1")

Clock = Callable[[], datetime]
ToolRoute = Callable[[Request, str, Clock, Any], Awaitable[JSONResponse]]

_STATUS: dict[str, int] = {
    "invalid_input": 400,
    "not_found": 404,
    "address_not_found": 404,
    "forbidden_field": 403,
    "rate_limited": 429,
    "internal_error": 500,
}


def status_for(envelope: dict[str, Any]) -> int:
    """The HTTP status for an envelope: 200 when ok, else by error code; other codes are
    business-rule refusals (diet conflict, stale quote, ...) and map to 409."""
    if envelope.get("ok") is True:
        return 200
    error = envelope.get("error")
    if not isinstance(error, dict):
        return 500
    return _STATUS.get(str(error.get("code")), 409)


def rest_tool(name: str) -> ToolRoute:
    """A route body that runs the registry tool `name` and answers with its envelope.

    Raises at import time for a name that is not in the registry.
    """
    if name not in TOOLS_BY_NAME:
        raise KeyError(f"no tool named {name!r}")

    async def call(request: Request, user_id: str, clock: Clock, raw: Any) -> JSONResponse:
        # Our own site signs in with a cookie; a bearer token is somebody's assistant.
        envelope = await run_tool(
            request_sessionmaker(request),
            user_id,
            name,
            raw,
            clock,
            via="agent" if _is_bearer(request) else "web",
            can_order=may_order(request),
        )
        return JSONResponse(envelope, status_code=status_for(envelope))

    return call


async def _body(request: Request) -> Any:
    return await read_json(request, envelope=True)


def _query(request: Request) -> dict[str, Any]:
    return dict(request.query_params)


# --- catalogue ----------------------------------------------------------------------------------

_search = rest_tool("search_restaurants")
_menu = rest_tool("get_menu")


@router.get("/restaurants")
async def search_restaurants(request: Request, user_id: UserDep, clock: ClockDep) -> JSONResponse:
    return await _search(request, user_id, clock, _query(request))


@router.get("/restaurants/{restaurant_id}/menu")
async def get_menu(
    restaurant_id: str, request: Request, user_id: UserDep, clock: ClockDep
) -> JSONResponse:
    return await _menu(request, user_id, clock, {**_query(request), "restaurant_id": restaurant_id})


_suggestions = rest_tool("get_suggestions")


@router.get("/suggestions")
async def get_suggestions(request: Request, user_id: UserDep, clock: ClockDep) -> JSONResponse:
    return await _suggestions(request, user_id, clock, {})


# --- cart ---------------------------------------------------------------------------------------

_view_cart = rest_tool("view_cart")
_clear_cart = rest_tool("clear_cart")
_add_to_cart = rest_tool("add_to_cart")
_update_cart_item = rest_tool("update_cart_item")


@router.get("/cart")
async def view_cart(request: Request, user_id: UserDep, clock: ClockDep) -> JSONResponse:
    return await _view_cart(request, user_id, clock, {})


@router.delete("/cart")
async def clear_cart(request: Request, user_id: UserDep, clock: ClockDep) -> JSONResponse:
    return await _clear_cart(request, user_id, clock, {})


@router.post("/cart/items")
async def add_to_cart(request: Request, user_id: UserDep, clock: ClockDep) -> JSONResponse:
    return await _add_to_cart(request, user_id, clock, await _body(request))


@router.patch("/cart/items/{line_id}")
async def update_cart_item(
    line_id: str, request: Request, user_id: UserDep, clock: ClockDep
) -> JSONResponse:
    body = await _body(request)
    raw: dict[str, Any] = {"line_id": line_id}  # the path picks the line, never the body
    if isinstance(body, dict) and "quantity" in body:
        raw["quantity"] = body["quantity"]
    return await _update_cart_item(request, user_id, clock, raw)


# --- orders -------------------------------------------------------------------------------------

_preview = rest_tool("preview_order")
_place = rest_tool("place_order")
_list_orders = rest_tool("list_orders")
_track = rest_tool("track_order")
_cancel = rest_tool("cancel_order")


@router.post("/orders/preview")
async def preview_order(request: Request, user_id: UserDep, clock: ClockDep) -> JSONResponse:
    return await _preview(request, user_id, clock, await _body(request))


@router.post("/orders")
async def place_order(request: Request, user_id: UserDep, clock: ClockDep) -> JSONResponse:
    return await _place(request, user_id, clock, await _body(request))


@router.get("/orders")
async def list_orders(request: Request, user_id: UserDep, clock: ClockDep) -> JSONResponse:
    return await _list_orders(request, user_id, clock, _query(request))


@router.get("/orders/{order_id}")
async def track_order(
    order_id: str, request: Request, user_id: UserDep, clock: ClockDep
) -> JSONResponse:
    return await _track(request, user_id, clock, {"order_id": order_id})


@router.post("/orders/{order_id}/cancel")
async def cancel_order(
    order_id: str, request: Request, user_id: UserDep, clock: ClockDep
) -> JSONResponse:
    return await _cancel(request, user_id, clock, {"order_id": order_id})


# --- approving an assistant's order (session cookie only) ---------------------------------------


class ApprovalOutput(Envelope):
    approval: Approval | None = None


@router.get("/approvals/{confirmation_id}")
async def read_approval(
    confirmation_id: str, request: Request, user_id: SessionUserDep, clock: ClockDep
) -> JSONResponse:
    """What the approval page shows. Reading it changes nothing."""

    async def work(ctx: Ctx) -> BaseModel:
        return await get_approval(ctx, confirmation_id)

    return await _run_service(request, user_id, clock, ApprovalOutput, work)


@router.post("/approvals/{confirmation_id}")
async def approve_order(
    confirmation_id: str, request: Request, user_id: SessionUserDep, clock: ClockDep
) -> JSONResponse:
    """The user's yes to exactly this quote. It orders nothing: their assistant then does."""

    async def work(ctx: Ctx) -> BaseModel:
        return await approve_quote(ctx, confirmation_id)

    return await _run_service(request, user_id, clock, ApprovalOutput, work)


# --- profile and addresses ----------------------------------------------------------------------

_get_profile = rest_tool("get_profile")
UNSET_FIELD = object()  # the edit did not mention this session-only field


class ProfileOutput(Envelope):
    profile: Profile | None = None


class AddressOutput(Envelope):
    address: AddressView | None = None


class AddressesOutput(Envelope):
    addresses: list[AddressView] | None = None


class _ProfileResult(BaseModel):
    profile: Profile
    messages: list[Message]


class _AddressResult(BaseModel):
    address: AddressView
    messages: list[Message]


class _AddressesResult(BaseModel):
    addresses: list[AddressView]
    messages: list[Message]


async def _run_service(
    request: Request,
    user_id: str,
    clock: Clock,
    output: type[Envelope],
    work: Callable[[Ctx], Awaitable[BaseModel]],
) -> JSONResponse:
    """Run a core service in one transaction and answer with an envelope, like a tool. The
    user's live streams hear of anything but a GET."""
    async with request_sessionmaker(request)() as session:
        try:
            result = await work(Ctx(session=session, user_id=user_id, now=clock))
            await session.commit()
            if request.method != "GET":
                notify(user_id)
            envelope = dump(ok(output, result))
        except DomainError as e:
            await session.rollback()
            envelope = dump(fail(output, e))
        except Exception as e:
            await session.rollback()
            envelope = dump(fail_internal(output, e))
    return JSONResponse(envelope, status_code=status_for(envelope))


@router.get("/profile")
async def get_profile(request: Request, user_id: UserDep, clock: ClockDep) -> JSONResponse:
    return await _get_profile(request, user_id, clock, {})


SESSION_ONLY_PROFILE_FIELDS = ("agent_spend_limit", "approve_on_site")


def _is_bearer(request: Request) -> bool:
    """Whether an authenticated request came with a token rather than the session cookie,
    as `deps._authenticate` recorded it. Anything but a recorded session counts as a token,
    so a route that somehow ran without authenticating gets the stricter treatment."""
    return auth_method(request) != "session"


@router.patch("/profile")
async def update_profile(request: Request, user_id: UserDep, clock: ClockDep) -> JSONResponse:
    body = await _body(request)
    by_token = _is_bearer(request)
    limit: object = UNSET_FIELD
    on_site: object = UNSET_FIELD
    if isinstance(body, dict):
        for field in SESSION_ONLY_PROFILE_FIELDS:
            if field in body and by_token:
                raise ApiError(
                    403,
                    "forbidden_field",
                    f"{field} can only be changed by the user, in Settings on the Twiggy "
                    "website, not with a token.",
                    details={"field": field},
                    envelope=True,
                )
        body = dict(body)
        limit = body.pop("agent_spend_limit", UNSET_FIELD)
        on_site = body.pop("approve_on_site", UNSET_FIELD)

    async def work(ctx: Ctx) -> BaseModel:
        if limit is not UNSET_FIELD:  # first, so a bad value refuses the whole edit early
            await set_agent_spend_limit(ctx, limit)
        if on_site is not UNSET_FIELD:
            await set_approve_on_site(ctx, on_site)
        edit = update_web_profile_with_token if by_token else update_web_profile
        profile, messages = await edit(ctx, body)
        return _ProfileResult(profile=profile, messages=messages)

    return await _run_service(request, user_id, clock, ProfileOutput, work)


@router.get("/addresses")
async def get_addresses(request: Request, user_id: UserDep, clock: ClockDep) -> JSONResponse:
    async def work(ctx: Ctx) -> BaseModel:
        return _AddressesResult(addresses=await list_addresses(ctx), messages=[])

    return await _run_service(request, user_id, clock, AddressesOutput, work)


@router.post("/addresses")
async def add_address(request: Request, user_id: UserDep, clock: ClockDep) -> JSONResponse:
    body = await _body(request)

    async def work(ctx: Ctx) -> BaseModel:
        address, messages = await add_web_address(ctx, body)
        return _AddressResult(address=address, messages=messages)

    return await _run_service(request, user_id, clock, AddressOutput, work)


@router.patch("/addresses/{address_id}")
async def update_address(
    address_id: str, request: Request, user_id: UserDep, clock: ClockDep
) -> JSONResponse:
    body = await _body(request)

    async def work(ctx: Ctx) -> BaseModel:
        address, messages = await update_web_address(ctx, address_id, body)
        return _AddressResult(address=address, messages=messages)

    return await _run_service(request, user_id, clock, AddressOutput, work)


# --- safety --------------------------------------------------------------------------------------


class SafetyOutput(Envelope):
    flagged_restaurants: list[FlaggedRestaurant] | None = None
    blocked: list[BlockedAttempt] | None = None
    totals: SafetyTotals | None = None


class _SafetyResult(BaseModel):
    flagged_restaurants: list[FlaggedRestaurant]
    blocked: list[BlockedAttempt]
    totals: SafetyTotals
    messages: list[Message]


@router.get("/safety")
async def get_safety(request: Request, user_id: UserDep, clock: ClockDep) -> JSONResponse:
    """The catalogue's flagged restaurants and the caller's own blocked calls (REST only).

    The sentences the sanitiser removed are the injection text itself: they go only to the
    session cookie (a person in the browser), never to a bearer token (an agent).
    """
    include_removed_text = not _is_bearer(request)

    async def work(ctx: Ctx) -> BaseModel:
        report = await safety_report(ctx, include_removed_text=include_removed_text)
        return _SafetyResult(
            flagged_restaurants=report.flagged_restaurants,
            blocked=report.blocked,
            totals=report.totals,
            messages=[],
        )

    return await _run_service(request, user_id, clock, SafetyOutput, work)


# --- personal tokens (session cookie only) ------------------------------------------------------


@router.get("/tokens")
async def get_tokens(user_id: SessionUserDep, session: SessionDep) -> JSONResponse:
    tokens = await list_personal_tokens(session, user_id)
    return JSONResponse(
        {
            "tokens": [
                {
                    "id": t.id,
                    "label": t.label,
                    "created_at": t.created_at.isoformat(),
                    "last_used_at": t.last_used_at.isoformat() if t.last_used_at else None,
                    "expires_at": t.expires_at.isoformat() if t.expires_at else None,
                    "can_order": t.can_order,
                }
                for t in tokens
            ]
        }
    )


@router.post("/tokens")
async def create_token(
    request: Request, user_id: SessionUserDep, session: SessionDep, clock: ClockDep
) -> JSONResponse:
    body = await read_json(request)
    if not isinstance(body, dict):
        raise ApiError(400, "invalid_input", "The request body must be a JSON object.")
    try:
        minted = await mint_personal_token(
            session, user_id, body.get("label"), clock(), can_order=body.get("can_order", True)
        )
    except DomainError as e:
        raise ApiError(400, e.code, e.message, details=e.details) from None
    await session.commit()
    # The only time the token is shown; keep it out of every cache.
    return JSONResponse(
        {
            "id": minted.id,
            "token": minted.token,
            "label": minted.label,
            "created_at": minted.created_at.isoformat(),
            "can_order": minted.can_order,
        },
        headers={"Cache-Control": "no-store"},
    )


@router.delete("/tokens/{token_id}")
async def delete_token(
    token_id: str, user_id: SessionUserDep, session: SessionDep, clock: ClockDep
) -> JSONResponse:
    if not await revoke_personal_token(session, user_id, token_id, clock()):
        raise ApiError(404, "not_found", "No such token.")
    await session.commit()
    notify(user_id)  # ends the live streams opened with it
    return JSONResponse({"id": token_id, "revoked": True})
