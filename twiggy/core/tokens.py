"""Bearer tokens: stored API tokens (`twg_…`) and short-lived signed internal tokens (`twi_…`).

API tokens are random; only their SHA-256 hash is stored. Internal tokens are not stored:
`twi_<user_id>.<expiry_unix>.<hmac>`, signed with INTERNAL_TOKEN_SECRET. Verification
never raises on bad input; anything it cannot accept returns None.

A personal token issued through OAuth (see `twiggy.core.oauth`) carries its audience on
its own row (`api_tokens.audience`): it verifies only when the caller names that resource.
Every other token ignores `resource`, so callers that name none refuse OAuth tokens.

A personal token can be made unable to place or cancel orders (`api_tokens.can_order`).
`verify_bearer` says so in its answer; the callers pass it on to `run_tool`, which refuses.
Internal and eval tokens can always order.
"""

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from twiggy.config import get_settings
from twiggy.core.constants import EVAL_TOKEN_TTL_DAYS
from twiggy.db.models import ApiToken, User

API_TOKEN_PREFIX = "twg_"
LAST_USED_RESOLUTION = timedelta(seconds=60)
INTERNAL_TOKEN_PREFIX = "twi_"

# token_urlsafe(32) is always 43 base64url characters.
_API_TOKEN_RE = re.compile(r"twg_[A-Za-z0-9_-]{43}")
_INTERNAL_TOKEN_RE = re.compile(r"twi_([A-Za-z0-9_]+)\.([0-9]{1,12})\.([0-9a-f]{64})")


@dataclass(frozen=True)
class Bearer:
    """Whom a valid bearer token speaks for, and whether it may place and cancel orders."""

    user_id: str
    can_order: bool


def new_id(prefix: str) -> str:
    """A random id such as `usr_3f…`: prefix plus 24 hex characters (no dots)."""
    return f"{prefix}_{secrets.token_hex(12)}"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def mint_api_token(
    session: AsyncSession,
    user_id: str,
    kind: Literal["eval", "personal"],
    label: str,
    now: datetime,
    *,
    ttl: timedelta | None = None,
    audience: str | None = None,
    can_order: bool = True,
) -> str:
    """Create a stored API token and return it. Eval tokens expire after
    EVAL_TOKEN_TTL_DAYS, always (a `ttl` for one is a mistake and raises ValueError);
    personal ones after `ttl`, or never without one. `audience`, if given, is the only
    resource the token will verify for. `can_order=False` makes a personal token that
    cannot place or cancel orders."""
    if kind == "eval":
        if not can_order:
            raise ValueError("eval tokens can always order")
        if ttl is not None:
            raise ValueError("eval tokens always last EVAL_TOKEN_TTL_DAYS; do not pass a ttl")
        ttl = timedelta(days=EVAL_TOKEN_TTL_DAYS)
    token = API_TOKEN_PREFIX + secrets.token_urlsafe(32)
    expires_at = now + ttl if ttl is not None else None
    session.add(
        ApiToken(
            id=new_id("tok"),
            user_id=user_id,
            token_hash=hash_token(token),
            kind=kind,
            label=label,
            expires_at=expires_at,
            created_at=now,
            audience=audience,
            can_order=can_order,
        )
    )
    await session.flush()
    return token


def _secret() -> bytes | None:
    secret = get_settings().INTERNAL_TOKEN_SECRET
    return secret.encode() if secret else None


# Domain-separates these signatures from any other HMAC made with the same secret.
_INTERNAL_SIGNING_CONTEXT = b"twi.v1|"


def _sign(secret: bytes, user_id: str, expiry: int) -> str:
    message = _INTERNAL_SIGNING_CONTEXT + f"{user_id}.{expiry}".encode()
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


def mint_internal_token(user_id: str, now: datetime, ttl_seconds: int = 300) -> str:
    """A short-lived token for internal callers. Raises if no secret is configured."""
    secret = _secret()
    if secret is None:
        raise RuntimeError("INTERNAL_TOKEN_SECRET is not set; cannot mint internal tokens")
    expiry = int(now.timestamp()) + ttl_seconds
    return f"{INTERNAL_TOKEN_PREFIX}{user_id}.{expiry}.{_sign(secret, user_id, expiry)}"


async def _verify_api_token(
    session: AsyncSession, token: str, now: datetime, resource: str | None
) -> Bearer | None:
    token_hash = hash_token(token)
    row = await session.scalar(select(ApiToken).where(ApiToken.token_hash == token_hash))
    if row is None or not hmac.compare_digest(row.token_hash, token_hash):
        return None
    if row.audience is not None and row.audience != resource:
        return None
    if row.revoked_at is not None:
        return None
    if row.expires_at is not None and now >= row.expires_at:
        return None
    # Every bearer request lands here; rewriting the row each time would make every MCP
    # call a write. A minute's resolution is plenty for "last used".
    if row.last_used_at is None or now - row.last_used_at >= LAST_USED_RESOLUTION:
        row.last_used_at = now
        await session.flush()
    return Bearer(user_id=row.user_id, can_order=row.can_order)


def _verify_internal_token(token: str, now: datetime) -> str | None:
    secret = _secret()
    if secret is None:
        return None  # fail closed
    match = _INTERNAL_TOKEN_RE.fullmatch(token)
    if match is None:
        return None
    user_id, expiry_text, mac = match.groups()
    expiry = int(expiry_text)
    if not hmac.compare_digest(mac, _sign(secret, user_id, expiry)):
        return None
    if now.timestamp() >= expiry:
        return None
    return user_id


async def verify_bearer(
    session: AsyncSession, token: str, now: datetime, *, resource: str | None = None
) -> Bearer | None:
    """Return whom a bearer token speaks for, or None if it is not valid.

    `resource` is the URL the token is presented to; a token issued through OAuth is
    valid only there.
    """
    if not isinstance(token, str):
        return None
    if _API_TOKEN_RE.fullmatch(token):
        return await _verify_api_token(session, token, now, resource)
    if token.startswith(INTERNAL_TOKEN_PREFIX):
        user_id = _verify_internal_token(token, now)
        if user_id is None:
            return None
        # A valid signature for a user that does not exist (deleted, or never was) is
        # refused here rather than failing later on a foreign key.
        exists = await session.scalar(select(User.id).where(User.id == user_id))
        return Bearer(user_id=user_id, can_order=True) if exists is not None else None
    return None
