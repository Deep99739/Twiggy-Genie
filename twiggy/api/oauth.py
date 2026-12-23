"""OAuth endpoints for MCP connectors (see `twiggy.core.oauth` for the rules).

Discovery (RFC 9728, RFC 8414) under /.well-known; registration, authorization and token
under /oauth, speaking OAuth's own error format; and the consent page's calls under
/api/oauth, which need the signed-in user's session cookie (never a bearer token), the
consent cookie the authorization endpoint set in the same browser, and, for the answer, a
JSON body (the CSRF rule). A GET never approves anything.
"""

import base64
import binascii
from typing import Any
from urllib.parse import parse_qsl, unquote

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from twiggy.api.deps import (
    ApiError,
    BodyTooLarge,
    ClientIpDep,
    ClockDep,
    SessionDep,
    SessionUserDep,
    read_body,
    read_json,
    require_json,
)
from twiggy.config import get_settings
from twiggy.core import oauth
from twiggy.core.accounts import parse_can_order
from twiggy.core.errors import DomainError
from twiggy.core.oauth import (
    AUTHORIZATION_SERVER_PATH,
    AUTHORIZE_PATH,
    AUTHORIZE_RATE_PER_MINUTE,
    CAPABILITIES,
    CONSENT_COOKIE,
    CONSENT_COOKIE_PATH,
    MCP_RESOURCE_PATH,
    PROTECTED_RESOURCE_PATH,
    REGISTER_PATH,
    REQUEST_TTL,
    TOKEN_PATH,
    TOKEN_RATE_PER_MINUTE_PER_IP,
    ConsentMismatch,
    OAuthError,
    RedirectError,
)
from twiggy.core.ratelimit import hit_rate_limit, retry_after_seconds

router = APIRouter()

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
FORM_TYPE = "application/x-www-form-urlencoded"


def _error(err: OAuthError, **headers: str) -> JSONResponse:
    return JSONResponse(err.body(), status_code=err.status, headers={**NO_STORE, **headers})


def _rate_limited(now_retry: int) -> JSONResponse:
    err = OAuthError("rate_limited", "Too many requests; retry after Retry-After seconds.", 429)
    return _error(err, **{"Retry-After": str(now_retry)})


# --- discovery ----------------------------------------------------------------------------------


@router.get(PROTECTED_RESOURCE_PATH + MCP_RESOURCE_PATH)
@router.get(PROTECTED_RESOURCE_PATH)
async def protected_resource() -> JSONResponse:
    return JSONResponse(oauth.protected_resource_metadata())


@router.get(AUTHORIZATION_SERVER_PATH)
async def authorization_server() -> JSONResponse:
    return JSONResponse(oauth.authorization_server_metadata())


# --- registration -------------------------------------------------------------------------------


def _string_list(body: dict[str, Any], key: str, default: list[str]) -> list[str]:
    value = body.get(key, default)
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise OAuthError("invalid_client_metadata", f"{key} must be a list of strings.")
    return value


@router.post(REGISTER_PATH)
async def register(
    request: Request, session: SessionDep, clock: ClockDep, ip: ClientIpDep
) -> JSONResponse:
    """Dynamic client registration (RFC 7591). Every client is public: whatever
    token_endpoint_auth_method it asks for, it gets `none` (§3.2.1 lets the server choose)."""
    now = clock()
    require_json(request)
    retry_after = await oauth.registration_limited(session, ip, now)
    await session.commit()  # keep the count even if this request then fails
    if retry_after is not None:
        return _rate_limited(retry_after)
    body = await read_json(request)
    try:
        if not isinstance(body, dict):
            raise OAuthError("invalid_client_metadata", "The body must be a JSON object.")
        if "authorization_code" not in _string_list(body, "grant_types", ["authorization_code"]):
            raise OAuthError(
                "invalid_client_metadata", "grant_types must include authorization_code."
            )
        if "code" not in _string_list(body, "response_types", ["code"]):
            raise OAuthError("invalid_client_metadata", "response_types must include code.")
        client = await oauth.register_client(
            session, name=body.get("client_name"), redirect_uris=body.get("redirect_uris"), now=now
        )
    except OAuthError as err:
        return _error(err)
    answer = {
        "client_id": client.id,
        "client_id_issued_at": int(client.created_at.timestamp()),
        "client_name": client.name,
        "redirect_uris": client.redirect_uris,
        "grant_types": ["authorization_code"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }
    return JSONResponse(answer, status_code=201, headers=NO_STORE)


# --- authorization ------------------------------------------------------------------------------


def _single_params(pairs: list[tuple[str, str]]) -> dict[str, str]:
    """The parameters as a dict; a repeated one is an error (RFC 6749 §3.1)."""
    params: dict[str, str] = {}
    for key, value in pairs:
        if key in params:
            raise OAuthError("invalid_request", f"{key} is repeated.")
        params[key] = value
    return params


@router.get(AUTHORIZE_PATH)
async def authorize(
    request: Request, session: SessionDep, clock: ClockDep, ip: ClientIpDep
) -> Response:
    """Check the request and send the browser to the consent page. Grants nothing."""
    now = clock()
    limited = await hit_rate_limit(
        session, f"oauth_authorize:ip:{ip}", AUTHORIZE_RATE_PER_MINUTE, now
    )
    await session.commit()
    if limited:
        return _rate_limited(retry_after_seconds(now))
    try:
        params = _single_params(request.query_params.multi_items())
        client = await oauth.get_client(session, params.get("client_id"))
        ask = oauth.check_authorization(client, params)
    except RedirectError as err:
        return RedirectResponse(err.location(), status_code=302, headers=NO_STORE)
    except OAuthError as err:
        return _error(err)
    started = await oauth.start_authorization(
        session,
        client=ask.client,
        redirect_uri=ask.redirect_uri,
        code_challenge=ask.code_challenge,
        state=ask.state,
        resource=ask.resource,
        now=now,
    )
    response = RedirectResponse(
        oauth.consent_url(started.handle), status_code=302, headers=NO_STORE
    )
    # Only this browser may answer the request (a newer sign-in here replaces it).
    response.set_cookie(
        CONSENT_COOKIE,
        started.browser,
        max_age=int(REQUEST_TTL.total_seconds()),
        **_consent_cookie_options(),
    )
    return response


def _consent_cookie_options() -> dict[str, Any]:
    return {
        "path": CONSENT_COOKIE_PATH,
        "secure": get_settings().COOKIE_SECURE,
        "httponly": True,
        "samesite": "lax",
    }


# --- the consent page's calls (session cookie only) ---------------------------------------------


def _gone() -> ApiError:
    return ApiError(404, "not_found", "This sign-in request has expired or was already answered.")


def _mismatch() -> ApiError:
    return ApiError(
        403,
        "consent_mismatch",
        "This sign-in request was started in another browser, so it cannot be answered "
        "here. Start connecting again from the app you are connecting.",
    )


def _answered(redirect: str) -> JSONResponse:
    """The answer, clearing the consent cookie: it is good for one answer only."""
    response = JSONResponse({"redirect_to": redirect}, headers=NO_STORE)
    response.delete_cookie(CONSENT_COOKIE, **_consent_cookie_options())
    return response


@router.get("/api/oauth/requests/{handle}")
async def consent_request(
    handle: str, request: Request, user_id: SessionUserDep, session: SessionDep, clock: ClockDep
) -> JSONResponse:
    """What the consent page shows. Reading it changes nothing. 403 `consent_mismatch`
    when this browser did not start the request (the page should say so, not ask)."""
    try:
        pending = await oauth.pending_request(
            session, handle, request.cookies.get(CONSENT_COOKIE), clock()
        )
    except ConsentMismatch:
        raise _mismatch() from None
    if pending is None:
        raise _gone()
    body = {
        "client_name": pending.client_name,
        "redirect_uri": pending.redirect_uri,
        "redirect_host": pending.redirect_host,
        "loopback": pending.loopback,
        "can": CAPABILITIES,
        "expires_at": pending.expires_at.isoformat(),
    }
    return JSONResponse(body, headers=NO_STORE)


@router.post("/api/oauth/requests/{handle}/approve")
async def approve(
    handle: str, request: Request, user_id: SessionUserDep, session: SessionDep, clock: ClockDep
) -> JSONResponse:
    """The user's explicit yes (a JSON POST with their session cookie, from the browser
    that started the request): the browser goes to `redirect_to`, which carries the code
    and the client's state. `can_order` false (the page's "Can place orders", unticked)
    gives the app a token that cannot place or cancel orders."""
    body = await read_json(request)
    if not isinstance(body, dict):
        raise ApiError(400, "invalid_input", "The request body must be a JSON object.")
    try:
        can_order = parse_can_order(body.get("can_order", True))
    except DomainError as e:
        raise ApiError(400, e.code, e.message, details=e.details) from None
    browser = request.cookies.get(CONSENT_COOKIE)
    try:
        redirect = await oauth.approve(
            session, handle, browser, user_id, clock(), can_order=can_order
        )
    except ConsentMismatch:
        raise _mismatch() from None
    if redirect is None:
        raise _gone()
    return _answered(redirect)


@router.post("/api/oauth/requests/{handle}/deny")
async def deny(
    handle: str, request: Request, user_id: SessionUserDep, session: SessionDep, clock: ClockDep
) -> JSONResponse:
    try:
        redirect = await oauth.deny(session, handle, request.cookies.get(CONSENT_COOKIE), clock())
    except ConsentMismatch:
        raise _mismatch() from None
    if redirect is None:
        raise _gone()
    return _answered(redirect)


# --- token --------------------------------------------------------------------------------------


def _basic_client_id(request: Request) -> str | None:
    """The client id from `Authorization: Basic`, for clients that send it there."""
    scheme, _, credential = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "basic":
        return None
    try:
        decoded = base64.b64decode(credential.strip(), validate=True).decode()
    except (binascii.Error, UnicodeDecodeError):
        return None
    return unquote(decoded.partition(":")[0]) or None


async def _form(request: Request) -> dict[str, str]:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != FORM_TYPE:
        raise OAuthError("invalid_request", f"Send the token request as {FORM_TYPE}.")
    try:
        body = await read_body(request)
        pairs = parse_qsl(body.decode(), keep_blank_values=False, strict_parsing=False)
    except (BodyTooLarge, UnicodeDecodeError):
        raise OAuthError("invalid_request", "The request body is not a valid form.") from None
    return _single_params(pairs)


@router.post(TOKEN_PATH)
async def token(
    request: Request, session: SessionDep, clock: ClockDep, ip: ClientIpDep
) -> JSONResponse:
    """Authorization code + PKCE for an access token (RFC 6749 §4.1.3).

    Every request counts toward the per-IP limit. Failed exchanges also count per
    (client_id, IP), and only they do: a sender who keeps failing for a client is held
    at 429, while that client's good exchanges from elsewhere go through.
    """
    now = clock()
    limited = await hit_rate_limit(
        session, f"oauth_token:ip:{ip}", TOKEN_RATE_PER_MINUTE_PER_IP, now
    )
    await session.commit()
    if limited:
        return _rate_limited(retry_after_seconds(now))
    client = None
    try:
        form = await _form(request)
        if form.get("grant_type") != "authorization_code":
            raise OAuthError(
                "unsupported_grant_type" if form.get("grant_type") else "invalid_request",
                "Only grant_type=authorization_code is supported.",
            )
        client = await oauth.get_client(session, form.get("client_id") or _basic_client_id(request))
        if client is None:
            raise OAuthError("invalid_client", "Unknown client_id.", 401)
        # Checked before the code is touched, so a refused request never spends one.
        retry_after = await oauth.token_failures_blocked(session, client.id, ip, now)
        if retry_after is not None:
            return _rate_limited(retry_after)
        code, verifier = form.get("code"), form.get("code_verifier")
        if not code or not verifier:
            raise OAuthError("invalid_request", "code and code_verifier are required.")
        issued = await oauth.exchange_code(
            session,
            code=code,
            client_id=client.id,
            redirect_uri=form.get("redirect_uri"),
            code_verifier=verifier,
            resource=form.get("resource"),
            now=now,
        )
    except OAuthError as err:
        if client is not None:
            await oauth.count_token_failure(session, client.id, ip, now)
        # Returned, not raised, so the session commits: a spent code stays spent, and the
        # failure stays counted.
        return _error(err)
    body = {
        "access_token": issued.access_token,
        "token_type": "Bearer",
        "expires_in": issued.expires_in,
    }
    return JSONResponse(body, headers=NO_STORE)
