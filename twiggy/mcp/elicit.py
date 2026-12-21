"""Asking the user, inside their own MCP client, before place_order creates an order.

In Genie the Confirm button is a click the model cannot fake. In a third-party client the
model passes the confirmation id itself, so where the client can show a form we also ask
the person directly, through MCP elicitation.

How it runs (MCP 2026-07-28, multi-round-trip requests). Our /mcp is stateless and
answers in JSON, so the server cannot push a request to the client in the middle of a
call; instead the call itself answers "input required" and the client calls again with
the person's answer:

1. place_order arrives from a client that declares form elicitation. The gate is `ask`.
   The handler runs place_order with every check, then raises `confirmation_pending`,
   which rolls the whole transaction back: no order, the quote is not consumed, and the
   cart and quote row locks are released. The MCP layer turns that into an
   `InputRequiredResult` whose form names the restaurant, the dishes and the total, plus
   a sealed state bound to this user and this confirmation id.
2. The client shows the form and calls place_order again with the answer and the state.
   With a valid state and a ticked yes the gate is `accepted` and place_order runs again
   from scratch, with every check, so the quote must still be active and unchanged. Any
   other answer is `declined` (`user_declined`, nothing ordered). An answer without a
   valid state is not an answer: the gate is `ask` again.

A made-up, stale or superseded id fails in step 1 with its own error, before any prompt,
and a budget challenge is raised (and recorded) before the prompt too. A client that does
not declare elicitation, or speaks an older protocol, gets the gate `off`: place_order
behaves exactly as before. Elicitation never replaces the confirmation id.

The sealed state never uses a per-process key: both the framework's encryption key and
our own MAC are derived from INTERNAL_TOKEN_SECRET with an `elicit.v1|` prefix, so any
replica can check it and it can never collide with a `twi.v1|` token signature. Without
that secret the gate is always `off`.

The ContextVar carries the gate from the MCP layer to the place_order handler without a
transport import in the registry.
"""

import hashlib
import hmac
import json
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from typing import Any, Literal, Protocol

from mcp_types import (
    ElicitRequest,
    ElicitRequestFormParams,
    ElicitResult,
    InputRequiredResult,
)
from mcp_types.version import MODERN_PROTOCOL_VERSIONS

from twiggy.core.constants import CONFIRMATION_TTL_SECONDS
from twiggy.core.errors import DomainError
from twiggy.core.types import OrderView

Gate = Literal["off", "ask", "accepted", "declined"]

CONFIRM_FIELD = "confirm"
PROMPT_KEY = "confirm_order"
# No longer than a confirmation id lives; placement re-checks the quote anyway.
STATE_TTL_SECONDS = CONFIRMATION_TTL_SECONDS
_CONTEXT = "elicit.v1|"
_KEY_LABEL = b"elicit.v1|request-state-key"
_MAX_NAME_CHARS = 80
_MAX_LINES = 20

_gate: ContextVar[Gate] = ContextVar("twiggy_elicit_gate", default="off")


def current_gate() -> Gate:
    return _gate.get()


@contextmanager
def gate(value: Gate) -> Iterator[None]:
    token = _gate.set(value)
    try:
        yield
    finally:
        _gate.reset(token)


# --- the sealed state ---------------------------------------------------------------------------


def request_state_key(secret: bytes) -> bytes:
    """The framework's request-state encryption key, derived from the app secret."""
    return hmac.new(secret, _KEY_LABEL, hashlib.sha256).digest()


def _mac(secret: bytes, user_id: str, confirmation_id: str, expiry: int) -> str:
    bound = json.dumps([user_id, confirmation_id, expiry], separators=(",", ":"))
    return hmac.new(secret, (_CONTEXT + bound).encode(), hashlib.sha256).hexdigest()


def seal_state(secret: bytes, user_id: str, confirmation_id: str, now: datetime) -> str:
    """`elicit.v1|<expiry>|<mac>`: proof that we asked this user about this id."""
    expiry = int(now.timestamp()) + STATE_TTL_SECONDS
    return f"{_CONTEXT}{expiry}|{_mac(secret, user_id, confirmation_id, expiry)}"


def open_state(
    secret: bytes, state: str, user_id: str, confirmation_id: str, now: datetime
) -> bool:
    """True only for an unexpired state sealed for exactly this user and id."""
    if not state.startswith(_CONTEXT):
        return False
    expiry_text, _, mac = state.removeprefix(_CONTEXT).partition("|")
    if not (expiry_text.isascii() and expiry_text.isdigit() and len(expiry_text) <= 12):
        return False
    expiry = int(expiry_text)
    # compare_digest raises TypeError on a non-ASCII str; a MAC we made is hex, so anything
    # else is simply not ours.
    if not mac.isascii():
        return False
    expected = _mac(secret, user_id, confirmation_id, expiry)
    if not hmac.compare_digest(mac.encode("ascii"), expected.encode("ascii")):
        return False
    return now.timestamp() < expiry


# --- deciding the gate ----------------------------------------------------------------------------


class CallContext(Protocol):
    """What `decide` reads from FastMCP's `Context` (duck-typed: no transport import)."""

    @property
    def request_context(self) -> Any: ...

    @property
    def session(self) -> Any: ...

    @property
    def input_responses(self) -> Any: ...

    @property
    def request_state(self) -> str | None: ...


def _declares_form_elicitation(ctx: CallContext) -> bool:
    rc = ctx.request_context
    if rc is None or rc.protocol_version not in MODERN_PROTOCOL_VERSIONS:
        return False  # older protocols: no way to ask during a stateless call
    capabilities = getattr(ctx.session, "client_capabilities", None)
    modes = getattr(capabilities, "elicitation", None)
    if modes is None:
        return False
    # An empty `elicitation: {}` predates modes and means form.
    return modes.form is not None or modes.url is None


def decide(
    ctx: CallContext,
    *,
    user_id: str,
    arguments: dict[str, Any],
    secret: bytes | None,
    now: datetime,
) -> Gate:
    """The gate for this place_order call (see the module docstring)."""
    if secret is None or not _declares_form_elicitation(ctx):
        return "off"
    confirmation_id = arguments.get("confirmation_id")
    state = ctx.request_state
    responses = ctx.input_responses
    if (
        not isinstance(confirmation_id, str)
        or state is None
        or not responses
        or not open_state(secret, state, user_id, confirmation_id.strip(), now)
    ):
        return "ask"
    reply = responses.get(PROMPT_KEY)
    if not isinstance(reply, ElicitResult):
        return "ask"
    content = reply.content or {}
    if reply.action == "accept" and content.get(CONFIRM_FIELD) is True:
        return "accepted"
    return "declined"


# --- the handler's side ---------------------------------------------------------------------------


def declined() -> DomainError:
    return DomainError(
        "user_declined",
        "The user did not confirm this order in the confirmation prompt, so nothing was "
        "ordered. Ask them what they would like to do; do not place it again unless they "
        "say yes.",
        severity="requires_buyer_input",
    )


def pending(confirmation_id: str, order: OrderView) -> DomainError:
    """Every check passed; ask the user. The caller rolls back on this error."""
    return DomainError(
        "confirmation_pending",
        "Waiting for the user to confirm this order in their client.",
        severity="requires_buyer_input",
        details={
            "confirmation_id": confirmation_id,
            "restaurant": order.restaurant.name,
            "lines": [{"name": ln.name, "quantity": ln.quantity} for ln in order.lines],
            "total": order.bill.total,
            "deliver_to": order.deliver_to.label,
        },
    )


# --- the MCP side -------------------------------------------------------------------------------


def _short(text: object) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= _MAX_NAME_CHARS else flat[: _MAX_NAME_CHARS - 1] + "…"


def prompt_message(details: dict[str, Any]) -> str:
    """Plain text: restaurant and dish names are shown as data, never as markup."""
    lines = details.get("lines") or []
    items = ", ".join(f"{ln['quantity']} × {_short(ln['name'])}" for ln in lines[:_MAX_LINES])
    if len(lines) > _MAX_LINES:
        items += f" and {len(lines) - _MAX_LINES} more"
    return (
        f"Place this order from {_short(details.get('restaurant', ''))}? {items}. "
        f"Total ₹{int(details.get('total', 0)):,}, delivered to "
        f"{_short(details.get('deliver_to', ''))}. Tick the box and accept to place it; "
        "nothing is ordered otherwise."
    )


def input_required(details: dict[str, Any], state: str) -> InputRequiredResult:
    form = ElicitRequestFormParams(
        message=prompt_message(details),
        requested_schema={
            "type": "object",
            "properties": {
                CONFIRM_FIELD: {
                    "type": "boolean",
                    "title": "Place this order",
                    "description": "Tick to place the order and pay the total shown.",
                    "default": False,
                }
            },
        },
    )
    return InputRequiredResult(
        input_requests={PROMPT_KEY: ElicitRequest(params=form)}, request_state=state
    )
