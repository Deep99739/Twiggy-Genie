"""Request-scoped dependencies: the database session, the clock, the client address, the
signed-in user, and the small HTTP helpers the routes share."""

import json
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from twiggy.config import get_settings
from twiggy.core.accounts import session_user
from twiggy.core.tokens import verify_bearer
from twiggy.core.types import Ctx
from twiggy.core.users import get_profile
from twiggy.db.session import get_sessionmaker

SESSION_COOKIE = "twiggy_session"
MAX_BODY_BYTES = 16 * 1024
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def request_sessionmaker(request: Request) -> async_sessionmaker[AsyncSession]:
    """The app's sessionmaker: the one `create_app` was given, else DATABASE_URL's."""
    maker: async_sessionmaker[AsyncSession] | None = request.app.state.sessionmaker
    return maker if maker is not None else get_sessionmaker()


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """One session and one transaction per request: commit on success, roll back on error."""
    async with request_sessionmaker(request)() as session:
        try:
            yield session
        except BaseException:
            await session.rollback()
            raise
        await session.commit()


def _utcnow() -> datetime:
    return datetime.now(UTC)


def get_clock() -> Callable[[], datetime]:
    """The clock routes read the time from; tests override it."""
    return _utcnow


def client_ip(request: Request) -> str:
    """The caller's address, as seen by our outermost trusted proxy.

    Clients can put anything in `x-forwarded-for`, so only the entries our own proxies
    appended are trusted: with N trusted hops, the N-th entry from the right. With no
    trusted proxies (the default) the header is ignored and the socket address is used.
    """
    peer = request.client.host if request.client else "unknown"
    hops = get_settings().TRUSTED_PROXY_HOPS
    if hops <= 0:
        return peer
    header = request.headers.get("x-forwarded-for", "")
    entries = [e.strip() for e in header.split(",") if e.strip()]
    return entries[-hops] if len(entries) >= hops else peer


# --- errors and bodies --------------------------------------------------------------------------


class ApiError(Exception):
    """An HTTP error answered as `{"error": {code, message, details?}}`.

    With `envelope=True` the body is instead the tool envelope (`ok: false`, `error` with a
    severity, `messages: []`), so /api/v1 failures look the same whatever step failed.
    """

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        headers: dict[str, str] | None = None,
        details: dict[str, Any] | None = None,
        envelope: bool = False,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers
        self.details = details
        self.envelope = envelope

    def response(self, *, envelope: bool = False) -> JSONResponse:
        """The JSON answer; `envelope=True` forces the envelope shape."""
        envelope = envelope or self.envelope
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if envelope:
            error["severity"] = "recoverable"
        if self.details:
            error["details"] = self.details
        body: dict[str, Any] = {"error": error}
        if envelope:
            body = {"ok": False, **body, "messages": []}
        return JSONResponse(body, status_code=self.status, headers=self.headers)


ENVELOPE_PREFIX = "/api/v1/"


async def api_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Answer an ApiError. Under /api/v1 it is always the tool envelope, so a client parses
    one shape whether auth, the body check or the route itself refused the request."""
    assert isinstance(exc, ApiError)
    return exc.response(envelope=request.url.path.startswith(ENVELOPE_PREFIX))


class BodyTooLarge(Exception):
    pass


async def read_body(request: Request) -> bytes:
    """Read the body, giving up as soon as it exceeds MAX_BODY_BYTES."""
    declared = request.headers.get("content-length", "").lstrip("0")
    # Check the length of the text first so int() never parses an absurdly long value.
    if (
        declared.isascii()
        and declared.isdigit()
        and (len(declared) > len(str(MAX_BODY_BYTES)) or int(declared) > MAX_BODY_BYTES)
    ):
        raise BodyTooLarge
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise BodyTooLarge
    return bytes(body)


async def read_json(request: Request, *, envelope: bool = False) -> Any:
    """The parsed JSON body (`{}` when empty). 413 if too large, 400 if not JSON."""
    try:
        body = await read_body(request)
    except BodyTooLarge:
        raise ApiError(413, "invalid_input", "Request body too large.", envelope=envelope) from None
    if not body.strip():
        return {}
    try:
        return json.loads(body)
    except (ValueError, RecursionError):  # RecursionError: absurdly deep nesting
        raise ApiError(
            400, "invalid_input", "The request body must be JSON.", envelope=envelope
        ) from None


def is_json(request: Request) -> bool:
    media_type = request.headers.get("content-type", "").split(";", 1)[0]
    return media_type.strip().lower() == "application/json"


def require_json(request: Request) -> None:
    """415 unless the request says its body is JSON.

    A cross-site form can only send form or text/plain bodies; JSON needs a CORS
    preflight, which this app never grants. So this stops forged cookie requests.
    """
    if not is_json(request):
        raise ApiError(
            415, "unsupported_media_type", "Send this request with Content-Type: application/json."
        )


def check_csrf(request: Request) -> None:
    """For cookie-authenticated requests: unsafe methods must be JSON (or, for a DELETE
    without a body, carry `X-Requested-With: fetch`). Either needs a preflight cross-site."""
    if request.method not in UNSAFE_METHODS:
        return
    if (
        request.method == "DELETE"
        and request.headers.get("x-requested-with", "").lower() == "fetch"
    ):
        return
    require_json(request)


# --- who is calling -----------------------------------------------------------------------------


AuthMethod = Literal["session", "bearer"]


def auth_method(request: Request) -> AuthMethod | None:
    """How `_authenticate` let this request in (`request.state.auth_method`), or None if
    it has not run. Routes read this rather than look at the headers again."""
    return getattr(request.state, "auth_method", None)


def may_order(request: Request) -> bool:
    """Whether the caller may place and cancel orders: anyone signed in, and any token but
    one made without it. False unless `_authenticate` said so."""
    return getattr(request.state, "can_order", False) is True


def _unauthorized(message: str) -> ApiError:
    return ApiError(401, "unauthorized", message, headers={"WWW-Authenticate": "Bearer"})


def _bearer(request: Request) -> str | None:
    scheme, _, credential = request.headers.get("authorization", "").strip().partition(" ")
    credential = credential.strip()
    return credential if scheme.lower() == "bearer" and credential else None


async def _authenticate(request: Request, now: datetime, *, allow_bearer: bool) -> str:
    """The caller's user id. An Authorization header, if present, decides on its own (no
    falling back to the cookie); otherwise the session cookie, with the CSRF rule."""
    maker = request_sessionmaker(request)
    if "authorization" in request.headers:
        if not allow_bearer:
            raise _unauthorized(
                "This can only be done from a signed-in browser session, not with a token."
            )
        token = _bearer(request)
        bearer = None
        if token is not None:
            async with maker() as session:
                bearer = await verify_bearer(session, token, now)
                if bearer is not None:
                    await session.commit()  # last_used_at
        if bearer is None:
            raise _unauthorized("Invalid or revoked bearer token.")
        request.state.auth_method = "bearer"
        request.state.can_order = bearer.can_order
        return bearer.user_id

    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie:
        async with maker() as session:
            user_id = await session_user(session, cookie, now)
        if user_id is not None:
            check_csrf(request)
            request.state.auth_method = "session"
            request.state.can_order = True
            return user_id
    raise _unauthorized("Log in, or send Authorization: Bearer <token>.")


ClockDep = Annotated[Callable[[], datetime], Depends(get_clock)]


async def current_user(request: Request, clock: ClockDep) -> str:
    """Bearer token first, then the session cookie; 401 otherwise."""
    return await _authenticate(request, clock(), allow_bearer=True)


async def session_only_user(request: Request, clock: ClockDep) -> str:
    """The session cookie only: a bearer token can never manage tokens or approve an order."""
    return await _authenticate(request, clock(), allow_bearer=False)


# "function" scope ends the dependency, and so commits, before the response is sent.
SessionDep = Annotated[AsyncSession, Depends(get_session, scope="function")]
ClientIpDep = Annotated[str, Depends(client_ip)]
UserDep = Annotated[str, Depends(current_user)]
SessionUserDep = Annotated[str, Depends(session_only_user)]


async def genie_turn_allowed(
    request: Request, user_id: UserDep, clock: ClockDep, session: SessionDep
) -> None:
    """403 for a Genie turn asked for with a token when that would get around the user's
    choices: Genie places orders with its own internal token after a typed yes, so a token
    that cannot order, or a program whose orders the user approves on Twiggy, must not be
    able to type it. A signed-in user is never refused, and reading a chat never is."""
    if request.method != "POST" or auth_method(request) == "session":
        return
    if not may_order(request):
        raise ApiError(
            403,
            "token_cannot_order",
            "Genie can place orders and this token cannot. The user can talk to Genie on the "
            "Twiggy website, or make a token that can place orders in Settings there.",
        )
    profile = await get_profile(Ctx(session=session, user_id=user_id, now=clock))
    if profile.approve_on_site:
        raise ApiError(
            403,
            "approval_required",
            "This user approves assistants' orders on Twiggy, so Genie takes messages only from "
            "them, on the website. Use the ordering tools or /api/v1/orders instead.",
        )
