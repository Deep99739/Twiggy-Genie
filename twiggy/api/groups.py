"""/api/groups: group orders.

The host's routes run the registry tools (`start_group_order`, `get_group_order`,
`lock_group_order`) with the usual auth: a bearer token or the session cookie.

A guest's routes (`/api/groups/{code}/…`) take no account at all: joining sets the guest
token in an HttpOnly, SameSite=Lax cookie named for the group's code and scoped to
`/api/groups` (Secure when COOKIE_SECURE). The token only ever opens its own group's routes:
every other door reads `twg_`/`twi_` bearer tokens or the `twiggy_session` cookie, and a
`twgst_` token is neither. A guest can join, read the roster and the menu, and set their own
dishes; nothing else. Guest POSTs must be JSON, which a cross-site form cannot send. Joins
are rate-limited per client address, adds per guest.

Every answer is the tool envelope (`ok`, `error`, `messages`), with the same status mapping
as /api/v1.
"""

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from twiggy.api.deps import (
    ApiError,
    ClientIpDep,
    ClockDep,
    UserDep,
    read_json,
    request_sessionmaker,
    require_json,
)
from twiggy.api.v1 import rest_tool, status_for
from twiggy.config import get_settings
from twiggy.core.errors import DomainError
from twiggy.core.groups import (
    GUEST_ADD_IP_RATE_PER_MINUTE,
    GUEST_ADD_RATE_PER_MINUTE,
    JOIN_RATE_PER_MINUTE,
    GroupView,
    GuestAllergens,
    GuestAuthError,
    authenticate_guest,
    guest_add_item,
    guest_menu,
    guest_view,
    join_group,
    looks_like_guest_token,
    normalize_code,
)
from twiggy.core.ratelimit import hit_rate_limit, retry_after_seconds
from twiggy.core.types import DishView, Message, RestaurantRef
from twiggy.mcp.envelope import Envelope, dump, fail, fail_internal, ok

router = APIRouter(prefix="/api/groups")

GUEST_COOKIE_PREFIX = "twiggy_guest_"
GUEST_COOKIE_PATH = "/api/groups"
GUEST_COOKIE_MAX_AGE = 24 * 60 * 60  # a group lasts at most two hours; a day is plenty
NO_STORE = {"Cache-Control": "no-store"}


class GroupOutput(Envelope):
    group: GroupView | None = None


class GuestMenuOutput(Envelope):
    restaurant: RestaurantRef | None = None
    dishes: list[DishView] | None = None
    untrusted_content: GuestAllergens | None = None


class _GroupResult(BaseModel):
    group: GroupView
    messages: list[Message]


# --- the host ----------------------------------------------------------------------------------

_start = rest_tool("start_group_order")
_get = rest_tool("get_group_order")
_lock = rest_tool("lock_group_order")


@router.post("")
async def start_group_order(request: Request, user_id: UserDep, clock: ClockDep) -> JSONResponse:
    return await _start(request, user_id, clock, await read_json(request, envelope=True))


@router.get("/current")
async def get_group_order(request: Request, user_id: UserDep, clock: ClockDep) -> JSONResponse:
    return await _get(request, user_id, clock, {})


@router.post("/current/lock")
async def lock_group_order(request: Request, user_id: UserDep, clock: ClockDep) -> JSONResponse:
    return await _lock(request, user_id, clock, {})


# --- guests ------------------------------------------------------------------------------------


def _cookie_name(code: str) -> str:
    return f"{GUEST_COOKIE_PREFIX}{code}"


def _guest_token(request: Request, code: str) -> str | None:
    normalized = normalize_code(code)
    return request.cookies.get(_cookie_name(normalized)) if normalized else None


def _unauthorized() -> ApiError:
    return ApiError(
        401, "unauthorized", "Join this group order from its link first.", envelope=True
    )


def _answer(envelope: dict[str, Any]) -> JSONResponse:
    """The /api/v1 status mapping, except that a guest's invalid input (a name or allergen
    the server refuses) is 422, with the field named in `details`."""
    error = envelope.get("error")
    invalid = isinstance(error, dict) and error.get("code") == "invalid_input"  # pyright: ignore[reportUnknownMemberType]
    status = 422 if invalid else status_for(envelope)
    return JSONResponse(envelope, status_code=status, headers=NO_STORE)


async def _body(request: Request) -> dict[str, Any]:
    require_json(request)
    raw = await read_json(request, envelope=True)
    if not isinstance(raw, dict):
        raise ApiError(
            400, "invalid_input", "The request body must be a JSON object.", envelope=True
        )
    return raw


async def _limited(request: Request, key: str, limit: int, now: Any) -> None:
    """Count one hit for `key`, committed on its own, and refuse past `limit`."""
    async with request_sessionmaker(request)() as session:
        limited = await hit_rate_limit(session, key, limit, now)
        await session.commit()
    if limited:
        raise ApiError(
            429,
            "rate_limited",
            "Too many requests; retry in a moment.",
            headers={"Retry-After": str(retry_after_seconds(now))},
            envelope=True,
        )


async def _run(
    request: Request,
    output: type[Envelope],
    work: Callable[[AsyncSession], Awaitable[BaseModel]],
) -> dict[str, Any]:
    """One transaction: commit on success, roll back on any refusal."""
    async with request_sessionmaker(request)() as session:
        try:
            result = await work(session)
            envelope = dump(ok(output, result))
            await session.commit()
        except GuestAuthError:
            await session.rollback()
            raise _unauthorized() from None
        except DomainError as e:
            await session.rollback()
            envelope = dump(fail(output, e))
        except Exception as e:
            await session.rollback()
            envelope = dump(fail_internal(output, e))
    return envelope


@router.post("/{code}/join")
async def join(request: Request, code: str, clock: ClockDep, ip: ClientIpDep) -> JSONResponse:
    now = clock()
    raw = await _body(request)
    await _limited(request, f"group_join:ip:{ip}", JOIN_RATE_PER_MINUTE, now)

    existing = _guest_token(request, code)
    if existing:
        # Already a guest of this group in this browser: the same guest, not a second one.
        async def view(session: AsyncSession) -> BaseModel:
            return _GroupResult(
                group=await guest_view(session, existing, now, code=code), messages=[]
            )

        try:
            return _answer(await _run(request, GroupOutput, view))
        except ApiError:
            pass  # a stale cookie: join afresh

    issued: list[str] = []

    async def work(session: AsyncSession) -> BaseModel:
        token, group = await join_group(
            session,
            code,
            name=raw.get("name", ""),  # each type-checked by join_group
            diet=raw.get("diet", ""),
            allergens=raw.get("allergens", []),
            now=now,
        )
        issued.append(token)
        return _GroupResult(group=group, messages=[])

    envelope = await _run(request, GroupOutput, work)
    response = _answer(envelope)
    if envelope.get("ok") is True and issued:
        response.set_cookie(
            _cookie_name(envelope["group"]["code"]),
            issued[0],
            max_age=GUEST_COOKIE_MAX_AGE,
            path=GUEST_COOKIE_PATH,
            secure=get_settings().COOKIE_SECURE,
            httponly=True,
            samesite="lax",
        )
    return response


@router.get("/{code}")
async def view_group(request: Request, code: str, clock: ClockDep) -> JSONResponse:
    token = _guest_token(request, code)
    if not token:
        raise _unauthorized()

    async def work(session: AsyncSession) -> BaseModel:
        return _GroupResult(group=await guest_view(session, token, clock(), code=code), messages=[])

    return _answer(await _run(request, GroupOutput, work))


@router.get("/{code}/menu")
async def menu(request: Request, code: str, clock: ClockDep) -> JSONResponse:
    token = _guest_token(request, code)
    if not token:
        raise _unauthorized()

    async def work(session: AsyncSession) -> BaseModel:
        return await guest_menu(session, token, clock(), code=code)

    return _answer(await _run(request, GuestMenuOutput, work))


@router.post("/{code}/items")
async def set_item(request: Request, code: str, clock: ClockDep, ip: ClientIpDep) -> JSONResponse:
    now = clock()
    token = _guest_token(request, code)
    # The token's shape, then the guest, before anything is counted: a made-up cookie
    # never writes a rate-limit row.
    if not token or not looks_like_guest_token(token):
        raise _unauthorized()
    async with request_sessionmaker(request)() as session:
        try:
            member_id = await authenticate_guest(session, token, code=code)
        except GuestAuthError:
            raise _unauthorized() from None
    raw = await _body(request)
    await _limited(request, f"group_add:member:{member_id}", GUEST_ADD_RATE_PER_MINUTE, now)
    await _limited(request, f"group_add:ip:{ip}", GUEST_ADD_IP_RATE_PER_MINUTE, now)

    async def work(session: AsyncSession) -> BaseModel:
        group = await guest_add_item(
            session,
            token,
            dish_id=raw.get("dish_id", ""),
            quantity=raw.get("quantity", 1),
            now=now,
            code=code,
        )
        return _GroupResult(group=group, messages=[])

    return _answer(await _run(request, GroupOutput, work))
