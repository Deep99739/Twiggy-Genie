"""Web sign-up and login: /api/auth/signup, /login, /demo, /logout and /me.

A successful sign-up or login sets the session token in an HttpOnly, SameSite=Lax cookie
(Secure when COOKIE_SECURE). Login failures always answer the same 401, whatever went
wrong, and both sign-up and login are rate-limited. Bodies must be JSON (415 otherwise),
which a cross-site form cannot send, so neither can be forged from another site.
"""

import hashlib
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from twiggy.api.deps import (
    SESSION_COOKIE,
    ApiError,
    ClientIpDep,
    ClockDep,
    SessionDep,
    UserDep,
    check_csrf,
    read_json,
    require_json,
)
from twiggy.config import get_settings
from twiggy.core.accounts import (
    Account,
    account_info,
    create_demo_user,
    log_in,
    log_out,
    session_user,
    sign_up,
    start_session,
)
from twiggy.core.constants import (
    DEMO_RATE_PER_MINUTE,
    LOGIN_RATE_PER_MINUTE,
    SESSION_TTL_DAYS,
)
from twiggy.core.errors import DomainError
from twiggy.core.live import notify
from twiggy.core.ratelimit import hit_rate_limit, retry_after_seconds

router = APIRouter(prefix="/api/auth")

INVALID_CREDENTIALS = "Invalid email or password"


def _account_body(account: Account) -> dict[str, Any]:
    return {
        "user_id": account.user_id,
        "email": account.email,
        "name": account.name,
        "onboarded": account.onboarded,
    }


def _cookie_options() -> dict[str, Any]:
    return {
        "path": "/",
        "secure": get_settings().COOKIE_SECURE,
        "httponly": True,
        "samesite": "lax",
    }


def _with_session_cookie(body: dict[str, Any], token: str) -> JSONResponse:
    # no-store: the answer sets a credential; no cache should keep it.
    response = JSONResponse(body, headers={"Cache-Control": "no-store"})
    response.set_cookie(
        SESSION_COOKIE, token, max_age=SESSION_TTL_DAYS * 24 * 60 * 60, **_cookie_options()
    )
    return response


def _rate_limited(retry_after: int, what: str) -> ApiError:
    return ApiError(
        429,
        "rate_limited",
        f"Too many {what} attempts; retry later.",
        headers={"Retry-After": str(retry_after)},
    )


async def _json_object(request: Request) -> dict[str, Any]:
    raw = await read_json(request)
    if not isinstance(raw, dict):
        raise ApiError(400, "invalid_input", "The request body must be a JSON object.")
    return raw


def _email_key(email: object) -> str:
    """Rate-limit key for an email: its hash, so the table never holds the address."""
    normalized = email.strip().lower() if isinstance(email, str) else ""
    return hashlib.sha256(normalized.encode()).hexdigest()


@router.post("/signup")
async def signup(
    request: Request, session: SessionDep, clock: ClockDep, ip: ClientIpDep
) -> JSONResponse:
    now = clock()
    require_json(request)
    limited = await hit_rate_limit(session, f"signup:ip:{ip}", LOGIN_RATE_PER_MINUTE, now)
    await session.commit()  # keep the count even if this request then fails
    if limited:
        raise _rate_limited(retry_after_seconds(now), "sign-up")
    raw = await _json_object(request)
    try:
        user_id = await sign_up(
            session,
            email=raw.get("email", ""),  # type-checked by sign_up
            password=raw.get("password", ""),
            name=raw.get("name", ""),
            now=now,
        )
    except DomainError as e:
        await session.rollback()
        raise ApiError(400, e.code, e.message, details=e.details) from None
    token = await start_session(session, user_id, now)
    account = await account_info(session, user_id)
    await session.commit()
    return _with_session_cookie(_account_body(account), token)


@router.post("/login")
async def login(
    request: Request, session: SessionDep, clock: ClockDep, ip: ClientIpDep
) -> JSONResponse:
    now = clock()
    require_json(request)
    raw = await _json_object(request)
    email, password = raw.get("email", ""), raw.get("password", "")
    # Count both, always, so neither limit can be dodged by tripping the other first.
    by_ip = await hit_rate_limit(session, f"login:ip:{ip}", LOGIN_RATE_PER_MINUTE, now)
    by_email = await hit_rate_limit(
        session, f"login:email:{_email_key(email)}", LOGIN_RATE_PER_MINUTE, now
    )
    await session.commit()
    if by_ip or by_email:
        raise _rate_limited(retry_after_seconds(now), "login")
    token = await log_in(session, email=email, password=password, now=now)
    if token is None:
        raise ApiError(401, "invalid_credentials", INVALID_CREDENTIALS)
    user_id = await session_user(session, token, now)
    assert user_id is not None  # created a moment ago in this transaction
    account = await account_info(session, user_id)
    await session.commit()
    return _with_session_cookie(_account_body(account), token)


@router.post("/demo")
async def demo(
    request: Request, session: SessionDep, clock: ClockDep, ip: ClientIpDep
) -> JSONResponse:
    """Sign the visitor in to a new demo account, ready to order from."""
    now = clock()
    require_json(request)
    limited = await hit_rate_limit(session, f"demo:ip:{ip}", DEMO_RATE_PER_MINUTE, now)
    await session.commit()
    if limited:
        raise _rate_limited(retry_after_seconds(now), "demo")
    user_id = await create_demo_user(session, now)
    token = await start_session(session, user_id, now)
    account = await account_info(session, user_id)
    await session.commit()
    return _with_session_cookie(_account_body(account), token)


@router.post("/logout")
async def logout(request: Request, session: SessionDep) -> JSONResponse:
    """End the session server-side and clear the cookie. Harmless without a session."""
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        check_csrf(request)
        user_id = await log_out(session, token)
        await session.commit()
        if user_id is not None:
            notify(user_id)  # ends the live streams opened with this session
    response = JSONResponse({"ok": True})
    response.delete_cookie(SESSION_COOKIE, **_cookie_options())
    return response


@router.get("/me")
async def me(user_id: UserDep, session: SessionDep) -> JSONResponse:
    return JSONResponse(_account_body(await account_info(session, user_id)))
