"""Web accounts: email sign-up, password login, cookie sessions, onboarding and personal tokens.

Passwords are hashed with argon2 (pwdlib's recommended settings) off the event loop, since
one hash is deliberately slow. A login creates a random session token; only its SHA-256 is
stored, so a database leak does not hand out live sessions. Eval users have no password and
can never log in. Nothing here commits, and no error message repeats an email or password.
"""

import asyncio
import math
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import cache
from typing import Any

from pwdlib import PasswordHash
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from twiggy.core.constants import CITY_CENTROIDS, SESSION_TTL_DAYS
from twiggy.core.errors import DomainError
from twiggy.core.geo import haversine_km, normalize_city
from twiggy.core.tokens import hash_token, mint_api_token, new_id
from twiggy.core.types import AddressView, Ctx, LatLng, Message, Profile
from twiggy.core.users import (
    ALLOWED_CITIES,
    DEFAULT_CITY,
    DEFAULT_DIET,
    UNSET,
    add_address,
    centroid_home,
    get_profile,
    set_default_address,
    update_profile,
)
from twiggy.db.models import ApiToken, Session, User
from twiggy.db.models import Profile as ProfileRow

MIN_PASSWORD_CHARS = 8
MAX_PASSWORD_CHARS = 128  # bounds the work one login request can ask the hasher to do
MAX_NAME_CHARS = 80
MAX_EMAIL_CHARS = 254
MAX_ADDRESS_LABEL_CHARS = 40
MAX_ADDRESS_LINE_CHARS = 200
MAX_TOKEN_LABEL_CHARS = 60
DEFAULT_TOKEN_LABEL = "Personal token"
ADDRESS_MAX_KM_FROM_CENTROID = 40.0  # farther coordinates are not believed; the centroid is used

# Deliberately simple: one @, no spaces, a dot in the domain. Real validation is a mail.
_EMAIL_RE = re.compile(r"[^@\s]{1,64}@[^@\s.]+(?:\.[^@\s.]+)+")
_SESSION_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")  # token_urlsafe(32)

_hasher = PasswordHash.recommended()


@cache
def _dummy_hash() -> str:
    """A hash to verify against when there is no real one, so timing does not reveal why."""
    return _hasher.hash(secrets.token_urlsafe(16))


async def _hash_password(password: str) -> str:
    return await asyncio.to_thread(_hasher.hash, password)


async def _verify_password(password: str, password_hash: str) -> tuple[bool, str | None]:
    """(valid, a rehash to store if the hasher's settings changed since it was made)."""
    return await asyncio.to_thread(_hasher.verify_and_update, password, password_hash)


async def _burn_a_verification() -> None:
    await _verify_password("not-the-password", await asyncio.to_thread(_dummy_hash))


def _invalid(field_name: str, message: str, **details: Any) -> DomainError:
    return DomainError("invalid_input", message, details={"field": field_name, **details})


def normalize_email(email: object) -> str | None:
    """The stored form of an email (trimmed, lower-case), or None if it is not plausible."""
    if not isinstance(email, str):
        return None
    normalized = email.strip().lower()
    if len(normalized) > MAX_EMAIL_CHARS or not _EMAIL_RE.fullmatch(normalized):
        return None
    return normalized


def _parse_password(password: object) -> str:
    if not isinstance(password, str) or not (
        MIN_PASSWORD_CHARS <= len(password) <= MAX_PASSWORD_CHARS
    ):
        raise _invalid(
            "password",
            f"Password must be {MIN_PASSWORD_CHARS} to {MAX_PASSWORD_CHARS} characters.",
        )
    return password


def _parse_text(value: object, field_name: str, max_chars: int, what: str) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text or len(text) > max_chars or not text.isprintable():
        raise _invalid(field_name, f"{what} must be 1 to {max_chars} printable characters.")
    return text


async def _user_id_for_email(session: AsyncSession, email: str) -> str | None:
    return await session.scalar(select(User.id).where(func.lower(User.email) == email))


# --- sign-up, login and sessions ----------------------------------------------------------------


async def sign_up(
    session: AsyncSession, *, email: str, password: str, name: str, now: datetime
) -> str:
    """Create a web account with a default profile and address; return the user id.

    Raises `invalid_input` for a malformed email, a password outside 8–128 characters, a
    blank or overlong name, or an email already registered (in any case). The duplicate is
    looked up first, so the unique index (whose error text would carry the email) is only
    hit by a concurrent sign-up for the same address.
    """
    normalized = normalize_email(email)
    if normalized is None:
        raise _invalid("email", "Enter a valid email address.")
    checked_password = _parse_password(password)
    checked_name = _parse_text(name, "name", MAX_NAME_CHARS, "Name")
    duplicate = _invalid("email", "An account with this email already exists. Log in instead.")
    if await _user_id_for_email(session, normalized) is not None:
        raise duplicate

    password_hash = await _hash_password(checked_password)
    user_id = new_id("usr")
    try:
        async with session.begin_nested():
            session.add(
                User(
                    id=user_id,
                    email=normalized,
                    password_hash=password_hash,
                    name=checked_name,
                    created_at=now,
                )
            )
            await session.flush()
    except IntegrityError:
        raise duplicate from None  # the database error names the email; drop it

    session.add(
        ProfileRow(
            user_id=user_id,
            diet=DEFAULT_DIET,
            allergens=[],
            allergens_untracked=[],
            budget=None,
            city=DEFAULT_CITY,
            is_eval=False,
            onboarded=False,
        )
    )
    session.add(centroid_home(user_id, DEFAULT_CITY))
    await session.flush()
    return user_id


def _demo_profile(user_id: str) -> ProfileRow:
    return ProfileRow(
        user_id=user_id,
        diet="veg",
        allergens=["peanut"],
        allergens_untracked=[],
        budget=500,
        city=DEFAULT_CITY,
        is_eval=False,
        onboarded=True,
    )


async def create_demo_user(session: AsyncSession, now: datetime) -> str:
    """A new account with its profile filled in, for a visitor who only wants to look around.

    Each visitor gets their own, so nobody meets another's cart. It has no password: it is
    reached only with the session made for it.
    """
    user_id = new_id("usr")
    session.add(
        User(
            id=user_id,
            email=f"demo+{user_id}@demo.twiggy.invalid",
            password_hash=None,
            name="Guest",
            created_at=now,
        )
    )
    await session.flush()  # the user row must exist before rows that reference it
    session.add(_demo_profile(user_id))
    session.add(centroid_home(user_id, DEFAULT_CITY))
    await session.flush()
    return user_id


async def save_demo_login(
    session: AsyncSession, *, email: str, password: str, now: datetime
) -> None:
    """Create the login the README publishes, or put its password and profile back."""
    normalized = normalize_email(email)
    user_id = await _user_id_for_email(session, normalized) if normalized else None
    if user_id is None:
        user_id = await sign_up(session, email=email, password=password, name="Guest", now=now)
    else:
        password_hash = await _hash_password(_parse_password(password))
        await session.execute(
            update(User).where(User.id == user_id).values(password_hash=password_hash)
        )
    await session.merge(_demo_profile(user_id))
    await session.flush()


async def start_session(session: AsyncSession, user_id: str, now: datetime) -> str:
    """Create a login session for `user_id`; return its token (stored only as a hash)."""
    token = secrets.token_urlsafe(32)
    session.add(
        Session(
            id=new_id("ses"),
            user_id=user_id,
            token_hash=hash_token(token),
            expires_at=now + timedelta(days=SESSION_TTL_DAYS),
        )
    )
    await session.flush()
    return token


async def log_in(session: AsyncSession, *, email: str, password: str, now: datetime) -> str | None:
    """A new session token if the email and password match a web account, else None.

    Unknown emails, eval users (no password) and malformed input still pay for one
    password verification, so the answer takes about as long either way.
    """
    normalized = normalize_email(email)
    usable = isinstance(password, str) and len(password) <= MAX_PASSWORD_CHARS
    user = None
    if normalized is not None and usable:
        user = await session.scalar(select(User).where(func.lower(User.email) == normalized))
    if user is None or user.password_hash is None:
        await _burn_a_verification()
        return None

    valid, rehashed = await _verify_password(password, user.password_hash)
    if not valid:
        return None
    if rehashed is not None:
        user.password_hash = rehashed
    # Housekeeping: this user's dead sessions go when they next log in.
    await session.execute(
        delete(Session).where(Session.user_id == user.id, Session.expires_at <= now)
    )
    return await start_session(session, user.id, now)


async def session_user(session: AsyncSession, token: str, now: datetime) -> str | None:
    """The user a session token belongs to, or None if it is unknown or expired."""
    if not isinstance(token, str) or not _SESSION_TOKEN_RE.fullmatch(token):
        return None
    return await session.scalar(
        select(Session.user_id).where(
            Session.token_hash == hash_token(token), Session.expires_at > now
        )
    )


async def log_out(session: AsyncSession, token: str) -> str | None:
    """End the session with this token, if there is one; return whose it was."""
    if not isinstance(token, str) or not _SESSION_TOKEN_RE.fullmatch(token):
        return None
    return await session.scalar(
        delete(Session).where(Session.token_hash == hash_token(token)).returning(Session.user_id)
    )


@dataclass(frozen=True)
class Account:
    user_id: str
    email: str
    name: str
    onboarded: bool


async def account_info(session: AsyncSession, user_id: str) -> Account:
    row = (
        await session.execute(
            select(User.email, User.name, ProfileRow.onboarded)
            .outerjoin(ProfileRow, ProfileRow.user_id == User.id)
            .where(User.id == user_id)
        )
    ).one_or_none()
    if row is None:
        raise DomainError("not_found", "No such account.")
    email, name, onboarded = row
    return Account(user_id=user_id, email=email, name=name, onboarded=bool(onboarded))


# --- onboarding and addresses -------------------------------------------------------------------


STRICTNESS: dict[str, int] = {"nonveg": 0, "eggetarian": 1, "veg": 2, "jain": 3}


def check_only_stricter(before: Profile, after: Profile) -> None:
    """Refuse a profile edit that loosens what the user's orders are held to.

    For edits made with a token. The food rules are there to hold an assistant, so it may
    add an allergy, choose a stricter diet or lower the budget, and never the other way:
    that takes the user, signed in.
    """
    untracked = {name.casefold() for name in after.allergens_untracked}
    # No diet yet (a sign-up not finished) is no rule to loosen.
    if STRICTNESS[after.diet or "nonveg"] < STRICTNESS[before.diet or "nonveg"]:
        field = "diet"
    elif not (
        set(before.allergens) <= set(after.allergens)
        and {name.casefold() for name in before.allergens_untracked} <= untracked
    ):
        field = "allergens"
    elif before.budget is not None and (after.budget is None or after.budget > before.budget):
        field = "budget"
    else:
        return
    raise DomainError(
        "forbidden_field",
        f"A token can make {field} stricter, not looser. Only the user can do that, in Settings "
        "on the Twiggy website.",
        severity="requires_buyer_input",
        details={"field": field},
    )


async def update_web_profile_with_token(
    ctx: Ctx, raw: dict[str, Any]
) -> tuple[Profile, list[Message]]:
    """`update_web_profile` for a token. A refusal must be rolled back by the caller, as any
    DomainError is. The profile is locked first, so two edits cannot pass each other."""
    await ctx.session.execute(
        select(ProfileRow)
        .where(ProfileRow.user_id == ctx.user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    before = await get_profile(ctx)
    profile, messages = await update_web_profile(ctx, raw)
    check_only_stricter(before, profile)
    return profile, messages


async def update_web_profile(ctx: Ctx, raw: dict[str, Any]) -> tuple[Profile, list[Message]]:
    """Apply a profile edit from the web app and mark the account onboarded.

    Values are normalised exactly as for eval users (aliases, canonical diet, implied
    allergens). A missing key leaves that field alone; `budget: null` clears the budget.
    `memory_enabled` (true or false) switches Genie's memory of the usual order.
    """
    if not isinstance(raw, dict):
        raise _invalid("(body)", "The request body must be a JSON object.")
    if "memory_enabled" in raw:
        memory = raw["memory_enabled"]
        if not isinstance(memory, bool):
            raise _invalid("memory_enabled", "memory_enabled must be true or false.")
        memory_row = await ctx.session.get(ProfileRow, ctx.user_id)
        if memory_row is not None:
            memory_row.memory_enabled = memory  # update_profile below reads this same row
    profile = await update_profile(
        ctx,
        diet=raw.get("diet"),
        allergens=raw.get("allergens"),
        city=raw.get("city"),
        budget=raw.get("budget", UNSET),
    )
    row = await ctx.session.get(ProfileRow, ctx.user_id)
    if row is not None:
        row.onboarded = True
        await ctx.session.flush()
    messages = []
    if profile.allergens_untracked:
        messages.append(
            Message(
                code="allergen_untracked",
                severity="info",
                content="These allergens are not tracked in the menu data and cannot be "
                f"checked: {', '.join(profile.allergens_untracked)}.",
                path="allergens",
            )
        )
    return profile, messages


def _coordinate(value: object, field_name: str, limit: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _invalid(field_name, f"{field_name} must be a number.")
    number = float(value)
    if not math.isfinite(number) or abs(number) > limit:
        raise _invalid(field_name, f"{field_name} must be between -{limit:g} and {limit:g}.")
    return number


async def add_web_address(ctx: Ctx, raw: dict[str, Any]) -> tuple[AddressView, list[Message]]:
    """Add an address from the web app.

    Coordinates are optional but must come as a pair; they are kept only within
    ADDRESS_MAX_KM_FROM_CENTROID of the named city's centre, otherwise the centre is used
    and a message says so. A city outside the six served ones is `invalid_input`.
    """
    if not isinstance(raw, dict):
        raise _invalid("(body)", "The request body must be a JSON object.")
    label = _parse_text(raw.get("label"), "label", MAX_ADDRESS_LABEL_CHARS, "Label")
    line = _parse_text(raw.get("line"), "line", MAX_ADDRESS_LINE_CHARS, "Address line")
    city_raw = raw.get("city")
    city = normalize_city(city_raw) if isinstance(city_raw, str) else None
    if city is None:
        raise _invalid("city", "We deliver only in these cities.", allowed=ALLOWED_CITIES)

    make_default = _make_default(raw)
    lat_raw, lng_raw = raw.get("lat"), raw.get("lng")
    if (lat_raw is None) != (lng_raw is None):
        raise _invalid("lat", "Give both lat and lng, or neither.")
    centroid = CITY_CENTROIDS[city]
    messages: list[Message] = []
    lat, lng = centroid.lat, centroid.lng
    if lat_raw is not None:
        point = LatLng(lat=_coordinate(lat_raw, "lat", 90), lng=_coordinate(lng_raw, "lng", 180))
        if haversine_km(point, centroid) <= ADDRESS_MAX_KM_FROM_CENTROID:
            lat, lng = point.lat, point.lng
        else:
            messages.append(
                Message(
                    code="address_moved_to_city_centre",
                    severity="info",
                    content=f"Those coordinates are more than "
                    f"{ADDRESS_MAX_KM_FROM_CENTROID:g} km from {city}, so the address was "
                    f"placed at the {city} city centre.",
                    path="lat",
                )
            )
    view = await add_address(
        ctx, label=label, line=line, city=city, lat=lat, lng=lng, make_default=make_default
    )
    return view, messages


def _make_default(raw: dict[str, Any]) -> bool:
    value = raw.get("make_default", False)
    if not isinstance(value, bool):
        raise _invalid("make_default", "make_default must be true or false.")
    return value


async def update_web_address(
    ctx: Ctx, address_id: str, raw: dict[str, Any]
) -> tuple[AddressView, list[Message]]:
    """Change one of the caller's addresses. Only `{"make_default": true}` is supported:
    a default is replaced by choosing another, never by un-setting it. Any other key is
    refused rather than ignored, so a client never believes it changed something."""
    if not isinstance(raw, dict):
        raise _invalid("(body)", "The request body must be a JSON object.")
    if unknown := sorted(set(raw) - {"make_default"}):
        raise _invalid(
            unknown[0],
            'Only {"make_default": true} can be sent here; to change an address, add a new one.',
            unknown=unknown,
        )
    if _make_default(raw) is not True:
        raise _invalid("make_default", 'Send {"make_default": true} to make this the default.')
    return await set_default_address(ctx, address_id), []


# --- personal API tokens ------------------------------------------------------------------------


@dataclass(frozen=True)
class MintedToken:
    id: str
    token: str = field(repr=False)  # shown to the user once, never logged
    label: str
    created_at: datetime
    can_order: bool


@dataclass(frozen=True)
class TokenInfo:
    id: str
    label: str
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime | None
    can_order: bool


def parse_can_order(value: object) -> bool:
    """The "Can place orders" choice: strictly true or false, never guessed."""
    if not isinstance(value, bool):
        raise _invalid("can_order", "can_order must be true or false.")
    return value


def _token_label(label: object) -> str:
    if label is None or (isinstance(label, str) and not label.strip()):
        return DEFAULT_TOKEN_LABEL
    return _parse_text(label, "label", MAX_TOKEN_LABEL_CHARS, "Label")


async def mint_personal_token(
    session: AsyncSession,
    user_id: str,
    label: str | None,
    now: datetime,
    *,
    can_order: object = True,
) -> MintedToken:
    """A new personal API token (no expiry; revocable) for connecting MCP clients. With
    `can_order` false it can do everything but place and cancel orders."""
    checked, may_order = _token_label(label), parse_can_order(can_order)
    token = await mint_api_token(session, user_id, "personal", checked, now, can_order=may_order)
    token_id = await session.scalar(
        select(ApiToken.id).where(ApiToken.token_hash == hash_token(token))
    )
    assert token_id is not None  # just flushed in this transaction
    return MintedToken(id=token_id, token=token, label=checked, created_at=now, can_order=may_order)


async def list_personal_tokens(session: AsyncSession, user_id: str) -> list[TokenInfo]:
    """The user's live personal tokens, newest first. Never their values."""
    rows = await session.scalars(
        select(ApiToken)
        .where(
            ApiToken.user_id == user_id,
            ApiToken.kind == "personal",
            ApiToken.revoked_at.is_(None),
        )
        .order_by(ApiToken.created_at.desc(), ApiToken.id)
    )
    return [
        TokenInfo(
            id=r.id,
            label=r.label or DEFAULT_TOKEN_LABEL,
            created_at=r.created_at,
            last_used_at=r.last_used_at,
            expires_at=r.expires_at,
            can_order=r.can_order,
        )
        for r in rows
    ]


async def revoke_personal_token(
    session: AsyncSession, user_id: str, token_id: str, now: datetime
) -> bool:
    """Revoke one of the user's live personal tokens; False if there is no such token."""
    revoked = await session.scalar(
        update(ApiToken)
        .where(
            ApiToken.id == token_id,
            ApiToken.user_id == user_id,
            ApiToken.kind == "personal",
            ApiToken.revoked_at.is_(None),
        )
        .values(revoked_at=now)
        .returning(ApiToken.id)
    )
    return revoked is not None
