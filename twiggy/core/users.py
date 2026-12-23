"""Users, profiles and addresses, including the public eval-user sign-up.

Input coming from outside (the eval endpoint, tools) is loose: aliases, numeric strings
and missing fields are accepted and normalised here. Only canonical values are stored,
because the dietary check compares them exactly. Nothing here commits.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Final, Literal, get_args

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from twiggy.core.constants import CITY_CENTROIDS
from twiggy.core.errors import DomainError
from twiggy.core.geo import normalize_city
from twiggy.core.policy import effective_allergens, normalize_allergens, normalize_diet
from twiggy.core.tokens import mint_api_token, new_id
from twiggy.core.types import AddressView, Allergen, City, Ctx, Diet, Profile
from twiggy.db.models import Address, Quote, User
from twiggy.db.models import Profile as ProfileRow


class _Unset(Enum):
    UNSET = "UNSET"


UNSET: Final = _Unset.UNSET
"""Marks an argument that was not given, where None is itself a meaningful value."""

HOME_LABEL = "Home"

DEFAULT_DIET: Diet = "nonveg"
DEFAULT_CITY: City = "Bengaluru"
ALLOWED_DIETS: list[str] = [*get_args(Diet), "vegan"]
ALLOWED_CITIES: list[str] = list(CITY_CENTROIDS)
MAX_BUDGET = 10_000_000  # rupees; far above any real order, well inside the int column
MIN_AGENT_SPEND_LIMIT = 1
MAX_AGENT_SPEND_LIMIT = 100_000  # rupees; the profiles CHECK constraint holds the same range
_DIGITS = re.compile(r"[0-9]{1,10}")  # bounded so int() never sees a huge string


@dataclass(frozen=True)
class EvalUser:
    user_id: str
    token: str
    profile: Profile
    warnings: list[str] = field(default_factory=list)


def _invalid(field_name: str, message: str, **details: Any) -> DomainError:
    return DomainError("invalid_input", message, details={"field": field_name, **details})


def _is_blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _parse_diet(value: object) -> tuple[Diet, list[Allergen]]:
    if not isinstance(value, str) or (parsed := normalize_diet(value)) is None:
        raise _invalid("diet", f"Unknown diet {value!r}.", allowed=ALLOWED_DIETS)
    return parsed


def _parse_city(value: object) -> City:
    if not isinstance(value, str) or (city := normalize_city(value)) is None:
        raise _invalid("city", f"Unknown city {value!r}.", allowed=ALLOWED_CITIES)
    return city


def _parse_allergens(value: object) -> tuple[list[Allergen], list[str]]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise _invalid("allergens", "allergens must be a list of strings.")
    return normalize_allergens(value)


def _parse_budget(value: object) -> int | None:
    """A whole, non-negative number of rupees; numeric strings like "500" are accepted."""
    if value is None:
        return None
    budget: int | None = None
    if isinstance(value, bool):
        budget = None
    elif isinstance(value, int):
        budget = value
    elif isinstance(value, float) and value.is_integer():
        budget = int(value)
    elif isinstance(value, str) and _DIGITS.fullmatch(value.strip()):
        budget = int(value.strip())
    if budget is None or budget < 0 or budget > MAX_BUDGET:
        raise _invalid("budget", "budget must be a whole, non-negative number of rupees or null.")
    return budget


def _parse_spend_limit(value: object) -> int | None:
    """A JSON whole number of rupees from 1 to 100,000, or None for no limit.

    Stricter than the budget: no numeric strings, floats or booleans, since the only
    caller is the Settings page, which sends a number.
    """
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not MIN_AGENT_SPEND_LIMIT <= value <= MAX_AGENT_SPEND_LIMIT
    ):
        raise _invalid(
            "agent_spend_limit",
            f"agent_spend_limit must be a whole number of rupees from {MIN_AGENT_SPEND_LIMIT} "
            f"to {MAX_AGENT_SPEND_LIMIT:,}, or null for no limit.",
            min=MIN_AGENT_SPEND_LIMIT,
            max=MAX_AGENT_SPEND_LIMIT,
        )
    return value


def _untracked_warning(untracked: list[str]) -> str:
    return (
        f"These allergens are not tracked in the menu data and cannot be checked: "
        f"{', '.join(untracked)}."
    )


def _centre_line(city: City) -> str:
    return f"{city} city centre"


def centroid_home(user_id: str, city: City) -> Address:
    """The default address every new user starts with: "Home" at the city centre."""
    centroid = CITY_CENTROIDS[city]
    return Address(
        id=new_id("adr"),
        user_id=user_id,
        label=HOME_LABEL,
        line=_centre_line(city),
        city=city,
        lat=centroid.lat,
        lng=centroid.lng,
        is_default=True,
    )


def _is_centroid_home(address: Address) -> bool:
    """Whether `address` is still the untouched "Home" a new user was given."""
    city = normalize_city(address.city)
    if city is None:
        return False
    centroid = CITY_CENTROIDS[city]
    return (
        address.label == HOME_LABEL
        and address.line == _centre_line(city)
        and (address.lat, address.lng) == (centroid.lat, centroid.lng)
    )


def _address_view(address: Address) -> AddressView:
    return AddressView(
        address_id=address.id, label=address.label, line=address.line, city=address.city
    )


async def _default_address(session: AsyncSession, user_id: str) -> Address | None:
    return await session.scalar(
        select(Address).where(Address.user_id == user_id, Address.is_default.is_(True)).limit(1)
    )


async def _profile_view(session: AsyncSession, row: ProfileRow) -> Profile:
    """The profile every caller sees and every dish check uses.

    Allergens are the effective ones (`policy.effective_allergens`): the stored tags and
    untracked names read again with today's alias table, so older rows are checked as
    strictly as new ones. Reads never write the row back.
    """
    address = await _default_address(session, row.user_id)
    allergens, untracked = effective_allergens(row.allergens, row.allergens_untracked)
    return Profile.model_validate(
        {
            "diet": row.diet,
            "allergens": allergens,
            "allergens_untracked": untracked,
            "budget": row.budget,
            "city": row.city,
            "default_address": _address_view(address) if address else None,
            "memory_enabled": row.memory_enabled,
            "agent_spend_limit": row.agent_spend_limit,
            "approve_on_site": row.approve_on_site,
        }
    )


async def create_eval_user(session: AsyncSession, raw: dict[str, Any], now: datetime) -> EvalUser:
    """Create an onboarded eval user with a default address and a 14-day API token.

    Every field is validated before anything is added to the session, so an invalid
    body leaves the session untouched. Unknown keys are ignored.
    """
    warnings: list[str] = []

    if _is_blank(raw.get("diet")):
        diet, implied = DEFAULT_DIET, []
        warnings.append(f"diet not given; defaulted to {DEFAULT_DIET}.")
    else:
        diet, implied = _parse_diet(raw["diet"])
        if implied:
            warnings.append(f"{raw['diet']!r} is stored as {diet} avoiding {', '.join(implied)}.")

    if _is_blank(raw.get("city")):
        city = DEFAULT_CITY
        warnings.append(f"city not given; defaulted to {DEFAULT_CITY}.")
    else:
        city = _parse_city(raw["city"])

    if raw.get("allergens") is None:
        allergens, untracked = [], []
        warnings.append("allergens not given; defaulted to none.")
    else:
        allergens, untracked = _parse_allergens(raw["allergens"])
    allergens = sorted({*allergens, *implied})
    if untracked:
        warnings.append(_untracked_warning(untracked))

    if "budget" not in raw:
        budget = None
        warnings.append("budget not given; no budget limit set.")
    else:
        budget = _parse_budget(raw["budget"])

    user_id = new_id("usr")
    session.add(User(id=user_id, email=f"eval+{user_id}@eval.twiggy.invalid", password_hash=None))
    await session.flush()  # the user row must exist before rows that reference it
    profile = ProfileRow(
        user_id=user_id,
        diet=diet,
        allergens=allergens,
        allergens_untracked=untracked,
        budget=budget,
        city=city,
        is_eval=True,
        onboarded=True,
    )
    session.add(profile)
    session.add(centroid_home(user_id, city))
    token = await mint_api_token(session, user_id, "eval", "eval", now)
    return EvalUser(
        user_id=user_id,
        token=token,
        profile=await _profile_view(session, profile),
        warnings=warnings,
    )


async def _profile_row(ctx: Ctx) -> ProfileRow:
    row = await ctx.session.get(ProfileRow, ctx.user_id)
    if row is None:
        raise DomainError("not_found", "No profile for this user.")
    return row


async def get_profile(ctx: Ctx) -> Profile:
    return await _profile_view(ctx.session, await _profile_row(ctx))


async def update_profile(
    ctx: Ctx,
    *,
    diet: str | None = None,
    allergens: list[str] | None = None,
    budget: int | str | None | Literal[_Unset.UNSET] = UNSET,
    city: str | None = None,
) -> Profile:
    """Change the given fields; `budget=None` clears the budget, UNSET leaves it alone.

    All values are validated before any is written. A diet that implies allergens
    (vegan) adds them to the resulting allergen list.
    """
    parsed_diet = _parse_diet(diet) if diet is not None else None
    parsed_city = _parse_city(city) if city is not None else None
    parsed_allergens = _parse_allergens(allergens) if allergens is not None else None
    parsed_budget = _parse_budget(budget) if budget is not UNSET else UNSET

    row = await _profile_row(ctx)
    if parsed_allergens is not None:
        tracked, untracked = parsed_allergens
        row.allergens, row.allergens_untracked = list(tracked), untracked
    if parsed_diet is not None:
        row.diet, implied = parsed_diet
        row.allergens = sorted({*row.allergens, *implied})
    if parsed_city is not None and parsed_city != row.city:
        row.city = parsed_city
        await _follow_city(ctx, parsed_city)
    if parsed_budget is not UNSET:
        row.budget = parsed_budget
    await ctx.session.flush()
    return await _profile_view(ctx.session, row)


async def set_agent_spend_limit(ctx: Ctx, limit: object) -> Profile:
    """Set the caller's agent spend limit; None removes it.

    Only the signed-in web app may call this (PATCH /api/v1/profile with a session
    cookie): no tool, token or Genie path reaches it. A lowered limit supersedes the
    caller's live preview when its total is now above the limit, so a confirmation
    issued under the old limit can never be placed.

    Takes the caller's mutex row exclusively, as an address change does: a preview in
    flight (which holds it shared) finishes first and its quote is then superseded here,
    and a preview that starts later waits and reads the new limit.
    """
    parsed = _parse_spend_limit(limit)
    await _lock_addresses(ctx)
    row = await _profile_row(ctx)
    row.agent_spend_limit = parsed
    if parsed is not None:
        await ctx.session.execute(
            update(Quote)
            .where(
                Quote.user_id == ctx.user_id,
                Quote.status == "active",
                Quote.total > parsed,
            )
            .values(status="superseded")
        )
    await ctx.session.flush()
    return await _profile_view(ctx.session, row)


async def set_approve_on_site(ctx: Ctx, on: object) -> Profile:
    """Turn "approve on Twiggy" on or off (strictly true or false).

    Like the spend limit, only the signed-in web app may call this. `place_order` reads it
    afresh, so turning it on also covers a preview an assistant already holds.
    """
    if not isinstance(on, bool):
        raise _invalid("approve_on_site", "approve_on_site must be true or false.")
    row = await _profile_row(ctx)
    row.approve_on_site = on
    await ctx.session.flush()
    return await _profile_view(ctx.session, row)


async def list_addresses(ctx: Ctx) -> list[AddressView]:
    """The caller's addresses, default first."""
    rows = await ctx.session.scalars(
        select(Address)
        .where(Address.user_id == ctx.user_id)
        .order_by(Address.is_default.desc(), Address.label, Address.id)
    )
    return [_address_view(a) for a in rows]


async def _lock_addresses(ctx: Ctx) -> None:
    """Take the caller's address mutex: their `users` row, locked until the transaction
    ends. Every change to the caller's addresses takes it first, so changes run one at a
    time and each sees the last one committed (locking the address rows themselves, in no
    fixed order, let two changes deadlock).

    FOR NO KEY UPDATE, not FOR UPDATE: rows that reference the user (a quote, a cart line,
    an order) take KEY SHARE on it when inserted, and must not wait on this.
    """
    await ctx.session.execute(
        select(User.id).where(User.id == ctx.user_id).with_for_update(key_share=True)
    )


async def hold_addresses(ctx: Ctx) -> None:
    """Wait for any change to the caller's addresses in flight, and keep new ones from
    starting until this transaction ends. Address reads that come after it see committed
    contents that cannot move underneath the caller (FOR SHARE on the mutex row)."""
    await ctx.session.execute(
        select(User.id).where(User.id == ctx.user_id).with_for_update(read=True)
    )


async def _clear_default(ctx: Ctx, keep: str | None = None) -> None:
    """Un-default every address of the caller except `keep`. Runs before a new default
    is set, so the one-default-per-user index never sees two."""
    query = update(Address).where(Address.user_id == ctx.user_id, Address.is_default.is_(True))
    if keep is not None:
        query = query.where(Address.id != keep)
    await ctx.session.execute(query.values(is_default=False))


async def _supersede_quotes_for(ctx: Ctx, address_id: str) -> None:
    """A moved address is a different delivery: its live confirmation must not be placed."""
    await ctx.session.execute(
        update(Quote)
        .where(
            Quote.user_id == ctx.user_id,
            Quote.status == "active",
            Quote.address_id == address_id,
        )
        .values(status="superseded")
    )


async def _follow_city(ctx: Ctx, city: City) -> None:
    """After a city change, move the default address to the new city's centre when it is
    still the starting "Home" or the caller's only address. A real address the user added
    alongside others is theirs to change; it is left alone."""
    await _lock_addresses(ctx)
    default = await _default_address(ctx.session, ctx.user_id)
    if default is None or default.city == city:
        return
    count = await ctx.session.scalar(
        select(func.count()).select_from(Address).where(Address.user_id == ctx.user_id)
    )
    if not (_is_centroid_home(default) or count == 1):
        return
    centroid = CITY_CENTROIDS[city]
    default.line = _centre_line(city)
    default.city = city
    default.lat, default.lng = centroid.lat, centroid.lng
    await _supersede_quotes_for(ctx, default.id)
    await ctx.session.flush()


async def add_address(
    ctx: Ctx,
    *,
    label: str,
    line: str,
    city: str,
    lat: float | None = None,
    lng: float | None = None,
    make_default: bool = False,
) -> AddressView:
    """Add an address; without coordinates it is placed at the city centroid.

    It becomes the default when `make_default` is set (every other address of the caller
    stops being the default, in this transaction) or when the caller has no default yet.
    """
    canonical = _parse_city(city)
    centroid = CITY_CENTROIDS[canonical]
    await _lock_addresses(ctx)
    if make_default:
        await _clear_default(ctx)
    address = Address(
        id=new_id("adr"),
        user_id=ctx.user_id,
        label=label,
        line=line,
        city=canonical,
        lat=centroid.lat if lat is None else lat,
        lng=centroid.lng if lng is None else lng,
        is_default=make_default or await _default_address(ctx.session, ctx.user_id) is None,
    )
    ctx.session.add(address)
    await ctx.session.flush()
    return _address_view(address)


async def set_default_address(ctx: Ctx, address_id: str) -> AddressView:
    """Make one of the caller's addresses the default; `address_not_found` for any other id."""
    await _lock_addresses(ctx)
    address = await resolve_address(ctx, address_id)
    await _clear_default(ctx, keep=address.id)
    address.is_default = True
    await ctx.session.flush()
    return _address_view(address)


async def resolve_address(ctx: Ctx, address_id: str | None) -> Address:
    """The caller's address with this id, or their default when no id is given."""
    if address_id is None:
        address = await _default_address(ctx.session, ctx.user_id)
    else:
        address = await ctx.session.scalar(
            select(Address).where(Address.id == address_id, Address.user_id == ctx.user_id)
        )
    if address is None:
        raise DomainError(
            "address_not_found",
            "No such address for this user.",
            details={"address_id": address_id},
        )
    return address
