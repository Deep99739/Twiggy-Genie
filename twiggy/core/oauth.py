"""OAuth 2.1 sign-in for MCP connectors: authorization code with PKCE (S256 only).

A connector (Claude, say) registers itself (RFC 7591, public client, no secret), sends the
user to the authorization endpoint, and the user approves on Twiggy's consent page while
signed in. The page's approve call turns the pending request into a code, which the client
exchanges, with its PKCE verifier, for an access token.

- Redirect URIs: Claude's callback exactly, or loopback (`http://127.0.0.1` or
  `http://localhost`) for desktop and CLI clients. A loopback URI matches on any port
  (RFC 8252 §7.3); everything else in it must match exactly.
- Codes live 60 seconds, are stored as their SHA-256 only, and are consumed by the first
  exchange attempt, good or bad.
  A replayed code also revokes the token it was first exchanged for (OAuth 2.1 §4.1.3).
- Access tokens are personal `twg_` tokens that expire after 30 days (no refresh tokens),
  so Settings lists and revokes them like any other. Each is bound to `{APP_URL}/mcp`
  (its audience), stored on the token's own row (`api_tokens.audience`); `verify_bearer`
  refuses it anywhere else. Its `oauth_tokens` row links it to its client and code. A
  user keeps at most MAX_CONNECTOR_TOKENS_PER_USER live ones; a new one revokes the oldest.
- A pending consent can be answered only from the browser that started it: the
  authorization endpoint sets a consent cookie whose nonce's hash the request stores.
- Registration is limited per IP (a minute and a day) and capped overall. Clients whose
  tokens are all revoked or expired are pruned after a day; at the cap, the oldest clients
  without a live token (and older than 15 minutes) make room.
- Every URL comes from APP_URL, never from the request's Host header.

Nothing here commits.
"""

import base64
import hashlib
import hmac
import math
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlsplit

from sqlalchemy import ColumnElement, and_, delete, exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from twiggy.config import get_settings
from twiggy.core.accounts import MAX_TOKEN_LABEL_CHARS
from twiggy.core.ratelimit import hit_rate_limit, retry_after_seconds, window_start
from twiggy.core.tokens import hash_token, mint_api_token, new_id
from twiggy.db.models import (
    ApiToken,
    OAuthClient,
    OAuthCode,
    OAuthRequest,
    OAuthToken,
    RateLimit,
)

CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
LOOPBACK_HOSTS = ("127.0.0.1", "localhost")

MCP_RESOURCE_PATH = "/mcp"
PROTECTED_RESOURCE_PATH = "/.well-known/oauth-protected-resource"
AUTHORIZATION_SERVER_PATH = "/.well-known/oauth-authorization-server"
AUTHORIZE_PATH = "/oauth/authorize"
TOKEN_PATH = "/oauth/token"
REGISTER_PATH = "/oauth/register"
# The web app's consent page; it reads and approves the request through /api/oauth.
CONSENT_PATH = "/authorize"

CODE_TTL = timedelta(seconds=60)
REQUEST_TTL = timedelta(minutes=10)
ACCESS_TOKEN_TTL = timedelta(days=30)
UNUSED_CLIENT_TTL = timedelta(days=1)
# Past a consent's and a code's life, so eviction never breaks a sign-in in progress.
EVICTABLE_AFTER = timedelta(minutes=15)

MAX_CLIENTS = 1000
MAX_CONNECTOR_TOKENS_PER_USER = 20
MAX_REDIRECT_URIS = 5
MAX_REDIRECT_URI_CHARS = 2000
MAX_CLIENT_NAME_CHARS = 100
MAX_STATE_CHARS = 1000
DEFAULT_CLIENT_NAME = "MCP client"
# Per IP. Generous: hosted Claude registers from a shared set of egress addresses.
REGISTER_RATE_PER_MINUTE = 60
REGISTER_DAILY_PER_IP = 200
AUTHORIZE_RATE_PER_MINUTE = 30  # per IP; each accepted request stores a row
TOKEN_RATE_PER_MINUTE_PER_IP = 300  # every token request; generous for shared egress
# Failed exchanges per (client_id, IP). Only failures count, and only from the sender's own
# address, so nobody can hold a real client at 429 with junk sent under its public id.
TOKEN_FAILURES_PER_MINUTE = 20

# Binds a pending consent to the browser that started it. Path-scoped to the consent API.
CONSENT_COOKIE = "twiggy_oauth_consent"
CONSENT_COOKIE_PATH = "/api/oauth"

# What a connected client can do, as the consent page says it.
CAPABILITIES = "search restaurants, manage your cart, and place orders you confirm"

# RFC 7636 §4.1: 43 to 128 unreserved characters. An S256 challenge is always 43.
_VERIFIER_RE = re.compile(r"[A-Za-z0-9\-._~]{43,128}")
_CHALLENGE_RE = re.compile(r"[A-Za-z0-9_-]{43}")
# Printable ASCII without spaces or a fragment; parsed further with urlsplit.
_LOOPBACK_RE = re.compile(r"http://(127\.0\.0\.1|localhost)(?::([0-9]{1,5}))?([/?][!-~]*)?")


class ConsentMismatch(Exception):
    """A pending consent answered (or read) from a browser other than the one that started
    it: someone else's sign-in, sent to this user to approve."""


class OAuthError(Exception):
    """An OAuth error (RFC 6749 §4.1.2.1 and §5.2): `error` code, description, status."""

    def __init__(self, error: str, description: str, status: int = 400) -> None:
        super().__init__(description)
        self.error = error
        self.description = description
        self.status = status

    def body(self) -> dict[str, str]:
        return {"error": self.error, "error_description": self.description}


# --- URLs ---------------------------------------------------------------------------------------


def base_url() -> str:
    """The server's public base URL, from APP_URL (never from a request's Host header)."""
    return get_settings().APP_URL.rstrip("/")


def resource_url() -> str:
    """The protected resource, and every OAuth token's audience: `{APP_URL}/mcp`."""
    return base_url() + MCP_RESOURCE_PATH


def resource_metadata_url() -> str:
    return base_url() + PROTECTED_RESOURCE_PATH + MCP_RESOURCE_PATH


def protected_resource_metadata() -> dict[str, Any]:
    """RFC 9728 metadata for /mcp."""
    return {
        "resource": resource_url(),
        "authorization_servers": [base_url()],
        "bearer_methods_supported": ["header"],
        "resource_name": "Twiggy",
    }


def authorization_server_metadata() -> dict[str, Any]:
    """RFC 8414 metadata. Public clients only, codes only, S256 only."""
    base = base_url()
    return {
        "issuer": base,
        "authorization_endpoint": base + AUTHORIZE_PATH,
        "token_endpoint": base + TOKEN_PATH,
        "registration_endpoint": base + REGISTER_PATH,
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
    }


# --- redirect URIs and PKCE ---------------------------------------------------------------------


def _loopback_parts(uri: str) -> tuple[str, str] | None:
    """(host, path-and-query) of an allowed loopback URI, or None if it is not one."""
    match = _LOOPBACK_RE.fullmatch(uri)
    if match is None or "#" in uri:
        return None
    host, port, rest = match.groups()
    if port is not None and not 0 < int(port) <= 65535:
        return None
    return host, rest or ""


def allowed_redirect_uri(uri: object) -> bool:
    """Claude's callback exactly, or a plain-HTTP loopback URI on any port."""
    if not isinstance(uri, str) or len(uri) > MAX_REDIRECT_URI_CHARS:
        return False
    return uri == CLAUDE_CALLBACK or _loopback_parts(uri) is not None


def redirect_matches(registered: list[str], requested: str) -> bool:
    """Whether `requested` is one of the client's registered redirect URIs: exactly, or for
    loopback, exactly but for the port (RFC 8252 §7.3: native apps pick a free port)."""
    if requested in registered:
        return True
    asked = _loopback_parts(requested)
    return asked is not None and any(_loopback_parts(r) == asked for r in registered)


def s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _with_query(uri: str, **params: str | None) -> str:
    query = urlencode({k: v for k, v in params.items() if v is not None})
    return f"{uri}{'&' if urlsplit(uri).query else '?'}{query}"


# --- clients ------------------------------------------------------------------------------------


def _client_name(name: object) -> str:
    if name is None:
        return DEFAULT_CLIENT_NAME
    text = name.strip() if isinstance(name, str) else ""
    if not text or len(text) > MAX_CLIENT_NAME_CHARS or not text.isprintable():
        raise OAuthError(
            "invalid_client_metadata",
            f"client_name must be 1 to {MAX_CLIENT_NAME_CHARS} printable characters.",
        )
    return text


def _redirect_uris(uris: object) -> list[str]:
    if not isinstance(uris, list) or not 1 <= len(uris) <= MAX_REDIRECT_URIS:
        raise OAuthError(
            "invalid_redirect_uri", f"redirect_uris must list 1 to {MAX_REDIRECT_URIS} URIs."
        )
    checked: list[str] = []
    for uri in uris:
        if not allowed_redirect_uri(uri):
            raise OAuthError(
                "invalid_redirect_uri",
                f"Only {CLAUDE_CALLBACK} and http://127.0.0.1 or http://localhost "
                "(any port) are allowed redirect URIs.",
            )
        checked.append(uri)
    return list(dict.fromkeys(checked))


def _live(now: datetime) -> ColumnElement[bool]:
    """Whether the ApiToken in the enclosing query is still usable."""
    return and_(
        ApiToken.revoked_at.is_(None),
        or_(ApiToken.expires_at.is_(None), ApiToken.expires_at > now),
    )


def _removable(now: datetime) -> ColumnElement[bool]:
    """Whether the OAuthClient in the enclosing query may go: no live token, no consent
    waiting, and no unexpired code (so no sign-in in progress is cut off)."""
    return and_(
        ~exists().where(
            OAuthToken.client_id == OAuthClient.id,
            ApiToken.id == OAuthToken.api_token_id,
            _live(now),
        ),
        ~exists().where(OAuthRequest.client_id == OAuthClient.id, OAuthRequest.expires_at > now),
        ~exists().where(OAuthCode.client_id == OAuthClient.id, OAuthCode.expires_at > now),
    )


async def _delete_clients(session: AsyncSession, ids: list[str], now: datetime) -> None:
    """Delete these clients, each with only its dead tokens' bindings (a revoked or expired
    token is refused whatever happens to its binding).

    The clients were chosen by an earlier query; if one got a live token since, its
    binding stays, the foreign key (no cascade, on purpose) refuses the client's delete,
    and that client is skipped. The delete also re-checks `_removable`, so a client that
    got a consent request or a code since is skipped too, rather than cascading them away.
    """
    dead_tokens = select(ApiToken.id).where(~_live(now))
    for client_id in ids:
        try:
            async with session.begin_nested():
                await session.execute(
                    delete(OAuthToken).where(
                        OAuthToken.client_id == client_id,
                        OAuthToken.api_token_id.in_(dead_tokens),
                    )
                )
                await session.execute(
                    delete(OAuthClient).where(OAuthClient.id == client_id, _removable(now))
                )
        except IntegrityError:
            continue  # it holds a live token now; it keeps its place


async def _prune_dead_clients(session: AsyncSession, now: datetime) -> None:
    """Clients older than UNUSED_CLIENT_TTL that may go (see `_removable`): never used, or
    every token revoked or expired (Claude registers anew on every fresh connection)."""
    ids = await session.scalars(
        select(OAuthClient.id).where(
            OAuthClient.created_at <= now - UNUSED_CLIENT_TTL, _removable(now)
        )
    )
    await _delete_clients(session, list(ids), now)


async def _evict_oldest(session: AsyncSession, now: datetime, count: int) -> None:
    """Make room at the cap: the `count` oldest clients that may go (see `_removable`),
    provided they are older than EVICTABLE_AFTER."""
    ids = await session.scalars(
        select(OAuthClient.id)
        .where(OAuthClient.created_at <= now - EVICTABLE_AFTER, _removable(now))
        .order_by(OAuthClient.created_at, OAuthClient.id)
        .limit(count)
    )
    await _delete_clients(session, list(ids), now)


async def _client_count(session: AsyncSession) -> int:
    return await session.scalar(select(func.count()).select_from(OAuthClient)) or 0


async def registration_limited(session: AsyncSession, ip: str, now: datetime) -> int | None:
    """Count one registration from `ip`: the Retry-After seconds when over the limit for
    the minute (REGISTER_RATE_PER_MINUTE) or the UTC day (REGISTER_DAILY_PER_IP), else None.

    The day is counted in the same `rate_limits` table, in a row whose window is the day's
    start. The caller commits.
    """
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    minute = await hit_rate_limit(session, f"oauth_register:ip:{ip}", REGISTER_RATE_PER_MINUTE, now)
    daily = await hit_rate_limit(session, f"oauth_register_day:ip:{ip}", REGISTER_DAILY_PER_IP, day)
    if daily:
        return max(1, math.ceil((day + timedelta(days=1) - now).total_seconds()))
    return retry_after_seconds(now) if minute else None


async def register_client(
    session: AsyncSession,
    *,
    name: object,
    redirect_uris: object,
    now: datetime,
    max_clients: int = MAX_CLIENTS,
) -> OAuthClient:
    """Register a public client. Raises OAuthError for bad metadata, and with status 503
    only when `max_clients` are registered and none can be evicted (every one has a live
    token or is younger than EVICTABLE_AFTER)."""
    checked_name = _client_name(name)
    uris = _redirect_uris(redirect_uris)
    await _prune_dead_clients(session, now)
    count = await _client_count(session)
    if count >= max_clients:
        await _evict_oldest(session, now, count - max_clients + 1)
        if await _client_count(session) >= max_clients:
            raise OAuthError(
                "temporarily_unavailable", "Too many registered clients; try again later.", 503
            )
    client = OAuthClient(id=new_id("cli"), name=checked_name, redirect_uris=uris, created_at=now)
    session.add(client)
    await session.flush()
    return client


async def get_client(session: AsyncSession, client_id: object) -> OAuthClient | None:
    if not isinstance(client_id, str) or not client_id:
        return None
    return await session.get(OAuthClient, client_id)


# --- authorization ------------------------------------------------------------------------------


@dataclass(frozen=True)
class AuthorizationAsk:
    """A checked authorization request, ready to wait for the user's consent."""

    client: OAuthClient
    redirect_uri: str
    code_challenge: str
    state: str | None
    resource: str


class RedirectError(OAuthError):
    """An authorization error to send back to the client's (already verified) redirect URI."""

    def __init__(self, error: str, description: str, redirect_uri: str, state: str | None):
        super().__init__(error, description)
        self.redirect_uri = redirect_uri
        self.state = state

    def location(self) -> str:
        return _with_query(
            self.redirect_uri,
            error=self.error,
            error_description=self.description,
            state=self.state,
        )


def check_authorization(client: OAuthClient | None, params: Mapping[str, str]) -> AuthorizationAsk:
    """Check an authorization request (RFC 6749 §4.1.1, RFC 7636, RFC 8707).

    An unknown client or a redirect URI the client did not register raises OAuthError:
    tell the user on our own page and never redirect. Anything else wrong raises
    RedirectError, which goes back to the client with its `state`.
    """
    if client is None:
        raise OAuthError("invalid_request", "Unknown client_id.")
    redirect_uri = params.get("redirect_uri")
    if not redirect_uri or not redirect_matches(client.redirect_uris, redirect_uri):
        raise OAuthError("invalid_request", "redirect_uri is missing or not registered.")
    state = params.get("state")
    if state is not None and len(state) > MAX_STATE_CHARS:
        raise OAuthError("invalid_request", f"state is longer than {MAX_STATE_CHARS} characters.")

    def refuse(error: str, description: str) -> RedirectError:
        return RedirectError(error, description, redirect_uri, state)

    if params.get("response_type") != "code":
        raise refuse("unsupported_response_type", "Only response_type=code is supported.")
    if params.get("code_challenge_method") != "S256":
        raise refuse("invalid_request", "PKCE is required: code_challenge_method must be S256.")
    challenge = params.get("code_challenge", "")
    if not _CHALLENGE_RE.fullmatch(challenge):
        raise refuse("invalid_request", "PKCE is required: send an S256 code_challenge.")
    resource = params.get("resource", resource_url())
    if resource != resource_url():
        raise refuse("invalid_target", f"The only resource here is {resource_url()}.")
    return AuthorizationAsk(client, redirect_uri, challenge, state, resource)


async def start_authorization(
    session: AsyncSession,
    *,
    client: OAuthClient,
    redirect_uri: str,
    code_challenge: str,
    state: str | None,
    resource: str,
    now: datetime,
) -> "Started":
    """Store a request waiting for consent: its handle for the consent page's URL, and the
    nonce for the consent cookie of the browser that may answer it."""
    await session.execute(delete(OAuthRequest).where(OAuthRequest.expires_at <= now))
    handle, browser = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    session.add(
        OAuthRequest(
            handle_hash=hash_token(handle),
            client_id=client.id,
            redirect_uri=redirect_uri,
            code_challenge=code_challenge,
            state=state,
            resource=resource,
            browser_hash=hash_token(browser),
            created_at=now,
            expires_at=now + REQUEST_TTL,
        )
    )
    await session.flush()
    return Started(handle=handle, browser=browser)


@dataclass(frozen=True)
class Started:
    handle: str
    browser: str = field(repr=False)  # the consent cookie's value


def consent_url(handle: str) -> str:
    return _with_query(base_url() + CONSENT_PATH, request=handle)


@dataclass(frozen=True)
class PendingRequest:
    """What the consent page shows: who is asking, and where the answer goes."""

    client_name: str
    redirect_uri: str
    redirect_host: str
    loopback: bool
    expires_at: datetime


def _same_browser(request: OAuthRequest, browser: str | None) -> bool:
    return bool(browser) and hmac.compare_digest(hash_token(browser or ""), request.browser_hash)


async def pending_request(
    session: AsyncSession, handle: str, browser: str | None, now: datetime
) -> PendingRequest | None:
    """The request for the consent page, None if unknown or expired. Raises
    ConsentMismatch if `browser` (the consent cookie) is not the one that started it."""
    row = (
        await session.execute(
            select(OAuthRequest, OAuthClient.name)
            .join(OAuthClient, OAuthClient.id == OAuthRequest.client_id)
            .where(OAuthRequest.handle_hash == hash_token(handle), OAuthRequest.expires_at > now)
        )
    ).first()
    if row is None:
        return None
    request, name = row
    if not _same_browser(request, browser):
        raise ConsentMismatch
    return PendingRequest(
        client_name=name,
        redirect_uri=request.redirect_uri,
        redirect_host=urlsplit(request.redirect_uri).hostname or "",
        loopback=_loopback_parts(request.redirect_uri) is not None,
        expires_at=request.expires_at,
    )


async def _take_request(
    session: AsyncSession, handle: str, browser: str | None, now: datetime
) -> OAuthRequest | None:
    """Consume a pending request: at most once, even under concurrent answers, and only
    from the browser that started it (ConsentMismatch otherwise, leaving it pending)."""
    handle_hash = hash_token(handle)
    found = await session.scalar(
        select(OAuthRequest).where(
            OAuthRequest.handle_hash == handle_hash, OAuthRequest.expires_at > now
        )
    )
    if found is None:
        return None
    if not _same_browser(found, browser):
        raise ConsentMismatch
    return await session.scalar(
        delete(OAuthRequest)
        .where(
            OAuthRequest.handle_hash == handle_hash,
            OAuthRequest.browser_hash == found.browser_hash,
        )
        .returning(OAuthRequest)
        .execution_options(populate_existing=True)
    )


async def approve(
    session: AsyncSession,
    handle: str,
    browser: str | None,
    user_id: str,
    now: datetime,
    *,
    can_order: bool = True,
) -> str | None:
    """The user said yes: issue a code; return where to send the browser. None if the
    request is unknown, expired or already answered; ConsentMismatch from another browser.
    `can_order` is the page's "Can place orders" choice, kept for the code's token."""
    request = await _take_request(session, handle, browser, now)
    if request is None:
        return None
    await session.execute(delete(OAuthCode).where(OAuthCode.expires_at <= now))
    code = secrets.token_urlsafe(32)
    session.add(
        OAuthCode(
            code_hash=hash_token(code),
            client_id=request.client_id,
            user_id=user_id,
            redirect_uri=request.redirect_uri,
            code_challenge=request.code_challenge,
            resource=request.resource,
            can_order=can_order,
            created_at=now,
            expires_at=now + CODE_TTL,
        )
    )
    await session.flush()
    return _with_query(request.redirect_uri, code=code, state=request.state)


async def deny(
    session: AsyncSession, handle: str, browser: str | None, now: datetime
) -> str | None:
    """The user said no: tell the client (`access_denied`). None and ConsentMismatch as
    for `approve`."""
    request = await _take_request(session, handle, browser, now)
    if request is None:
        return None
    return _with_query(request.redirect_uri, error="access_denied", state=request.state)


def _failure_key(client_id: str, ip: str) -> str:
    return f"oauth_token_fail:{client_id}:{ip}"


async def token_failures_blocked(
    session: AsyncSession, client_id: str, ip: str, now: datetime
) -> int | None:
    """Retry-After seconds if `ip` has failed TOKEN_FAILURES_PER_MINUTE exchanges for
    `client_id` this minute, else None. Only reads: a good exchange is never counted."""
    count = await session.scalar(
        select(RateLimit.count).where(
            RateLimit.key == _failure_key(client_id, ip),
            RateLimit.window_start == window_start(now),
        )
    )
    return retry_after_seconds(now) if (count or 0) >= TOKEN_FAILURES_PER_MINUTE else None


async def count_token_failure(
    session: AsyncSession, client_id: str, ip: str, now: datetime
) -> None:
    """Count one failed exchange from `ip` for `client_id`. The caller commits."""
    await hit_rate_limit(session, _failure_key(client_id, ip), TOKEN_FAILURES_PER_MINUTE, now)


# --- token exchange -----------------------------------------------------------------------------


@dataclass(frozen=True)
class IssuedToken:
    access_token: str = field(repr=False)
    expires_in: int


def _invalid_grant(description: str) -> OAuthError:
    return OAuthError("invalid_grant", description)


CONNECTOR_SUFFIX = " (connector)"


def _token_label(client_name: str) -> str:
    """`<client name> (connector)`, shortening the name, never the suffix, to fit."""
    room = MAX_TOKEN_LABEL_CHARS - len(CONNECTOR_SUFFIX)
    name = client_name if len(client_name) <= room else client_name[: room - 1] + "…"
    return name + CONNECTOR_SUFFIX


async def _revoke_replayed(session: AsyncSession, code_hash: str, now: datetime) -> None:
    """A spent code came back: revoke the token it was exchanged for, if any (OAuth 2.1
    §4.1.3), since either that exchange or this one was not the real client."""
    token_id = await session.scalar(
        select(OAuthToken.api_token_id).where(OAuthToken.code_hash == code_hash)
    )
    if token_id is not None:
        await session.execute(
            update(ApiToken)
            .where(ApiToken.id == token_id, ApiToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )


async def _revoke_beyond_cap(session: AsyncSession, user_id: str, keep: str, now: datetime) -> None:
    """Keep the user's newest MAX_CONNECTOR_TOKENS_PER_USER live connector tokens (`keep`,
    the one just issued, always among them); revoke the rest. Settings tokens don't count."""
    older = (
        select(ApiToken.id)
        .join(OAuthToken, OAuthToken.api_token_id == ApiToken.id)
        .where(
            ApiToken.user_id == user_id,
            ApiToken.id != keep,
            ApiToken.revoked_at.is_(None),
            or_(ApiToken.expires_at.is_(None), ApiToken.expires_at > now),
        )
        .order_by(ApiToken.created_at.desc(), ApiToken.id.desc())
        .offset(MAX_CONNECTOR_TOKENS_PER_USER - 1)
    )
    await session.execute(
        update(ApiToken).where(ApiToken.id.in_(older.scalar_subquery())).values(revoked_at=now)
    )


async def exchange_code(
    session: AsyncSession,
    *,
    code: str,
    client_id: str,
    redirect_uri: str | None,
    code_verifier: str,
    resource: str | None,
    now: datetime,
) -> IssuedToken:
    """Exchange a code for an access token (RFC 6749 §4.1.3, RFC 7636 §4.6).

    The code is deleted first, so it is spent even when the exchange then fails: the
    caller must commit after an OAuthError too (which also keeps a replay's revocation).
    """
    code_hash = hash_token(code)
    row = await session.scalar(
        delete(OAuthCode).where(OAuthCode.code_hash == code_hash).returning(OAuthCode)
    )
    if row is None:
        await _revoke_replayed(session, code_hash, now)
        raise _invalid_grant("The code is unknown or already used.")
    if row.client_id != client_id:
        raise _invalid_grant("The code was issued to another client.")
    if now >= row.expires_at:
        raise _invalid_grant("The code has expired.")
    if redirect_uri != row.redirect_uri:
        raise _invalid_grant("redirect_uri does not match the authorization request.")
    if not _VERIFIER_RE.fullmatch(code_verifier) or not hmac.compare_digest(
        s256(code_verifier), row.code_challenge
    ):
        raise _invalid_grant("The code_verifier does not match the code_challenge.")
    if resource is not None and resource != row.resource:
        raise OAuthError("invalid_target", "resource does not match the authorization request.")

    client = await session.get(OAuthClient, row.client_id)
    assert client is not None  # the code's foreign key cascades from the client
    token = await mint_api_token(
        session,
        row.user_id,
        "personal",
        _token_label(client.name),
        now,
        ttl=ACCESS_TOKEN_TTL,
        audience=row.resource,
        can_order=row.can_order,
    )
    token_id = await session.scalar(
        select(ApiToken.id).where(ApiToken.token_hash == hash_token(token))
    )
    assert token_id is not None  # flushed a moment ago in this transaction
    session.add(
        OAuthToken(
            api_token_id=token_id,
            client_id=client.id,
            resource=row.resource,
            code_hash=code_hash,
            created_at=now,
        )
    )
    await session.flush()
    await _revoke_beyond_cap(session, row.user_id, token_id, now)
    return IssuedToken(access_token=token, expires_in=int(ACCESS_TOKEN_TTL.total_seconds()))
