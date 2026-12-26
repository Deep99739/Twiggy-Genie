"""One Genie turn, from the user's message to the stored turn, as a stream of events.

Code, not the model, decides when an order is placed. The model's toolset has no
`place_order`; the server calls it itself, and only when all of these hold:

- the user's reply is a plain yes (`classify_reply`, which is strict);
- the previous turn showed a preview (a `preview` part, written by the server from a real
  `preview_order` result), and
- that preview's confirmation id is still the user's active quote for their cart as it is
  now (`get_pending_quote`).

The turn, in order (see `_Turn.play`):

1. Load the profile, cart and recent orders over /mcp, and the pending quote and the
   previous turns from the database.
2. `shown` is the confirmation id of the last preview the previous turn showed.
3. A typed yes or no to `shown` that is no longer pending because it was placed (the
   Confirm button over REST, or a second yes racing the first): show that order and stop.
   Never "nothing was ordered", and never a fresh preview to say yes to again.
4. A typed yes to `shown`, still pending: place it. Placed: say so and stop. Above ₹2,000
   or the budget for the first time: show the preview again, quoting the exact total and
   the limit the server named, and stop. Refused, or `shown` went stale, expired or was
   superseded: say so in plain words (`notice`) and let the model show a fresh preview
   (step 7).
   A typed no to `shown`: say nothing was ordered and ask what to change; that question
   counts as asked, so the next turn acts.
5. Read the intent. Allergies the user states are added to the profile first (never
   removed), with a notice. The message is merged into the chat's order brief (what they
   asked for so far, see twiggy.genie.brief), which is stored at once.
6. Ask or act (`decide`). Asking is one question, and stops the turn.
7. Run the model with the system prompt, the last turns as history (the two most recent
   whole, older ones as plain text, see twiggy.genie.history), the toolset (no
   ordering tools, every call held to the brief, a preview's confirmation id removed from
   what it sees, see twiggy.genie.toolset) and a cap of MODEL_CALL_LIMIT model calls. Tool
   calls the model makes in one step run one at a time, in its order (they share one cart).
   Once a preview is up, the last line is written by code, not asked of the model.
8. Emit `usage`, store the turn, emit `done`.

The models are GENIE_INTENT_MODEL and GENIE_MODEL, each backed by its fallback setting
(see twiggy.genie.models): a provider error on the first is retried on the fallback before
anything has streamed. `usage.model` names the model that answered the turn's last call.

The user's message is stored before any of this runs, and the reply when the turn ends (see
twiggy.genie.turns). While it runs the turn keeps its lease (`keep_lease`).

An exception anywhere, or the turn running past TURN_DEADLINE_SECONDS, ends the turn with
a generic `error` and the turn's reference (the details go to the log); the turn is still
stored and `done` still comes last. The deadline never cuts off an order being placed: one
that passes before `place_order` is called prevents the call, and from the call on only
PLACEMENT_SECONDS bounds it. A call that gives no answer in that time is looked up, and the
user is told what became of it, or to check their orders; never that nothing was ordered.
A server that is stopping gives turns a while to finish (`finish_running`), and cuts the rest
off with a line that says so.

Database sessions are short and never span a model call or a tool call: the tool calls go
over HTTP to this same server, which needs pool connections of its own to answer them.
"""

import asyncio
import contextlib
import dataclasses
import logging
import re
import time
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from pydantic import ValidationError
from pydantic_ai import Agent
from pydantic_ai.exceptions import FallbackExceptionGroup, ModelAPIError, UsageLimitExceeded
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    PartDeltaEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    UserPromptPart,
)
from pydantic_ai.models import Model
from pydantic_ai.usage import RunUsage, UsageLimits
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from twiggy.core.catalog import dish_names, read_request
from twiggy.core.constants import REASK_THRESHOLD_INR
from twiggy.core.live import notify
from twiggy.core.policy import normalize_allergens
from twiggy.core.query_diet import some_are_veg
from twiggy.core.quotes import PendingQuote, get_pending_quote, get_quote_outcome
from twiggy.core.tokens import new_id
from twiggy.core.types import Ctx
from twiggy.core.users import get_profile, update_profile
from twiggy.db.models import ChatTurn, Dish, Restaurant
from twiggy.db.models import Profile as ProfileRow
from twiggy.db.session import get_sessionmaker
from twiggy.genie import stream as ev
from twiggy.genie import turns
from twiggy.genie.brief import (
    Brief,
    after_clearing,
    cart_conflict,
    held_preview,
    leaving_out,
    merge,
    note,
    spared_by,
    standing,
)
from twiggy.genie.choice import (
    CHOOSE,
    SUGGEST,
    adds_more,
    asks_again,
    asks_what,
    keeps_it,
    leaves_the_pick,
    may_add,
    may_lock,
    may_replace,
    reminders,
    turns_down_an_offer,
)
from twiggy.genie.claims import (
    ADDERS,
    CORRECTIONS,
    REMOVERS,
    Claim,
    ask_to_order,
    false_claim,
    offer_found,
    plain_truth,
)
from twiggy.genie.confirm import classify_reply, only_approves, says_stop, says_to_order
from twiggy.genie.decide import WHAT_CHIPS, WHAT_QUESTION, TurnState, decide, greeting
from twiggy.genie.history import FULL_HISTORY_TURNS, NO_REPLY, build_history
from twiggy.genie.intent import (
    Intent,
    only_points,
    own_allergies,
    parse_intent,
    speaks_of_others,
    unlabelled,
)
from twiggy.genie.mcp_client import TwiggyConnection, connect_twiggy
from twiggy.genie.models import (
    TracedModel,
    failure_kind,
    genie_intent_model,
    genie_model,
    model_calls_into,
    served_models,
    should_fall_back,
)
from twiggy.genie.prompt import build_system_prompt
from twiggy.genie.speech import ERROR_SPEECH, budget_is_the_limit, spoken_text
from twiggy.genie.swaps import swap_note
from twiggy.genie.toolset import (
    DRAFT_ORDER,
    PREVIEW,
    Closing,
    GenieTools,
    Held,
    Step,
    closing_line,
    genie_tools,
    missed_note,
    status_line,
)
from twiggy.genie.tracing import Trace, log_as
from twiggy.genie.tracing import ms_since as _ms_since

logger = logging.getLogger(__name__)

# A whole turn, model calls and tool calls together, ends with a generic error past this
# (the turn is still stored). Well above a normal turn; it bounds a provider that stalls.
TURN_DEADLINE_SECONDS = 120.0
# place_order has a bound of its own, and so has finding out what became of it after no answer.
PLACEMENT_SECONDS = 20.0
PLACEMENT_CHECK_SECONDS = 5.0
# What a turn gets at least, once an order was placed or refused, to say so and end.
WRAP_UP_SECONDS = 10.0
# How long a stopping server waits for the turns it cut off to be stored.
CUT_OFF_SECONDS = 3.0
# The model gets at most this many calls per turn; past it the turn ends with a notice.
MODEL_CALL_LIMIT = 12
MAX_BROKEN_REPLIES = 2  # a reply that breaks off partway is asked for again this often
# Tool results that refuse something (an allergen, a closed restaurant) reach the model as
# ordinary results, not errors, so they never spend this budget. It covers what pydantic-ai
# itself bounces back to the model: arguments that fail the tool's schema and unknown tool
# names (place_order, say). Three lets the model correct itself a few times without one
# bad call ending the turn; MODEL_CALL_LIMIT bounds the whole loop either way.
TOOL_RETRIES = 3
HISTORY_TURNS = 20
# "I can add that one if you'd like.": "go ahead" answers it as it would a question.
_OFFER = re.compile(r"let me know|(?:if|would) you(?:['’]d| would)? like", re.IGNORECASE)
# "Shall I place the order?", asked in words after the card has scrolled away.
_ABOUT_PLACING = re.compile(
    r"\b(?:place|confirm)\b|\border\s+(?:kar|place|confirm|it|now)\b|\bcheck\s*out\b",
    re.IGNORECASE,
)
_HINDI_YES = re.compile(
    r"\b(?:haa?n?|ji|th?ik|theek|chl|chlo|chalo|kr|kar|krdo|krde|kardo|bhej\w*|mangwa\w*|jaldi|accha)\b",
    re.IGNORECASE,
)
_CANCELS = re.compile(r"\bcan[cs][ae]ll?(?:ed|ing|ation)?\b|\bcancle\b", re.IGNORECASE)
_HINDI_WORDS = re.compile(
    r"\b(?:ruk\w*|mat|kar\w*|abhi|bhai|yaar|nah[iy]n?|nhi|hai|hain|aap\w*|kya|doon|mein)\b", re.I
)
MAX_CORRECTIONS = 1  # a false claim is sent back this often; then code writes the reply
OFFERING_TOOLS = frozenset({"search_restaurants", "get_menu"})

ORDER_PLACED = "Order placed. I'll keep you posted here."
ORDER_PLACED_UNREAD = "Your order went through. You'll find it in your orders."
ORDER_UNKNOWN = (
    "I couldn't confirm whether your order went through. Check your orders before you try again."
)
ALREADY_PLACED = "That order is already placed. I'll keep you posted here."
# A "no" to a preview that was already placed, worded by what the order is now.
ALREADY_PLACED_ON_NO = (
    "That order is already placed. You can still cancel it from your orders until it "
    "leaves the restaurant."
)
CANCEL_IT_HERE = (
    "Ye order place ho chuka hai. Restaurant se nikalne tak aap ise upar Cancel order dabakar "
    "cancel kar sakte hain."
)
PLACED_ON_NO_BY_STATUS = {
    "OUT_FOR_DELIVERY": "That order is already placed and on its way, so it can't be cancelled.",
    "DELIVERED": "That order was already placed, and it has been delivered.",
    "CANCELLED": "That order was already placed, and it has since been cancelled.",
}
PLACED_ON_NO_UNKNOWN = "That order is already placed. You'll find it in your orders."
STOPPED_NOTICE = "You stopped this reply. Anything already in your cart is still there."
NOT_ORDERED = "Okay, I haven't ordered anything. What would you like to change?"
# A thumbs-up is easily sent by mistake, so it does not spend money.
SAY_YES = "Great! Tap Confirm order, or type yes, and I'll place it."
SAY_YES_HINGLISH = "Badhiya! Confirm order dabaiye, ya haan likhiye, aur order ho jayega."
HELD = "Okay, I've stopped. Nothing is ordered. What would you like to do?"
HELD_HINGLISH = "Theek hai, ruk gaya. Kuch order nahi hua. Ab kya karna hai?"
STALE_HINT = "The last preview is no longer valid. Show the user a fresh preview."
ENGLISH_HINT = "The user wrote this message in English. Reply in English, with no Hindi words."
# A preview can be superseded for several reasons (a newer preview, a changed address, a
# lowered spend limit) that the stale path cannot tell apart, so it names none of them.
STALE_NOTICE = "That preview is no longer valid, so I haven't ordered anything."
GENERIC_ERROR = "Something went wrong on our side. Try again."
NOT_PLACED = "so I haven't ordered anything."
OVER_SPEND_LIMIT = (
    "That's above the spending limit you set in Settings, so I haven't ordered anything. "
    "Raise it there if you want to go ahead."
)
# What the user is told when place_order refuses. The tool's own message is written for
# an agent ("call place_order again with ..."), so it never reaches the user.
PLACE_FAILURES = {
    "confirmation_invalid": STALE_NOTICE,
    "confirmation_superseded": STALE_NOTICE,
    "confirmation_expired": f"That preview expired, {NOT_PLACED}",
    "quote_stale": f"The cart or prices changed after the preview, {NOT_PLACED}",
    "restaurant_closed": f"The restaurant has just closed, {NOT_PLACED}",
    "allergen_conflict": (
        f"Something in your cart no longer fits your diet or allergies, {NOT_PLACED}"
    ),
    "diet_conflict": f"Something in your cart no longer fits your diet or allergies, {NOT_PLACED}",
    "budget_ack_mismatch": f"The total changed after you confirmed it, {NOT_PLACED}",
    "cart_limit_exceeded": f"The total is above the order limit, {NOT_PLACED}",
    "over_spend_limit": OVER_SPEND_LIMIT,
    "rate_limited": f"Too many requests just now, {NOT_PLACED} Try again in a moment.",
}
ADDRESS_CHANGED = f"The delivery address changed after the preview, {NOT_PLACED}"
PLACE_FAILED = f"I couldn't place that order, {NOT_PLACED}"
TURN_LIMIT_NOTICE = (
    "I stopped there: that needed more steps than one reply allows. Tell me how to carry on."
)
# Turns run in their own tasks (see `run_turn`); keep a reference until each finishes.
_running: dict[str, tuple["_Turn", asyncio.Task[None]]] = {}  # by turn id

_agent: Agent[None, str] = Agent(name="genie", retries={"tools": TOOL_RETRIES})


# --- pure helpers ----------------------------------------------------------------------------


def preview_data(result: dict[str, Any]) -> dict[str, Any]:
    """The `preview` event's data: the preview_order result, confirmation id included."""
    return {k: v for k, v in result.items() if k not in {"ok", "error", "next_step"}}


def _rupees(amount: int) -> str:
    return f"₹{amount:,}"


def over_limit_text(total: int, reasons: Sequence[str], budget: int | None) -> str:
    """The second confirmation, quoting the exact total and the limit it is above.

    With both reasons, the lower limit is named: the budget if it is under ₹2,000.
    """
    if budget_is_the_limit(reasons, budget):
        limit = f"your {_rupees(budget)} budget" if budget is not None else "your budget"
    else:
        limit = _rupees(REASK_THRESHOLD_INR)
    amount = _rupees(total)
    return f"That comes to {amount}, which is above {limit}. Shall I place it for {amount}?"


def place_failure_text(error: dict[str, Any]) -> str:
    """User copy for a place_order refusal: known codes by name, anything else generic."""
    details = error.get("details")
    reason = details.get("reason") if isinstance(details, dict) else None
    if error.get("code") == "quote_stale" and reason == "address_changed":
        return ADDRESS_CHANGED
    return PLACE_FAILURES.get(str(error.get("code")), PLACE_FAILED)


def already_placed_on_no(order: dict[str, Any] | None) -> str:
    """What a "no" to an already-placed preview says, from the order as track_order reads
    it now: cancel is offered only while the order is still cancellable. None (the order
    could not be read): no promise either way."""
    if order is None:
        return PLACED_ON_NO_UNKNOWN
    if order.get("cancellable") is True:
        return ALREADY_PLACED_ON_NO
    return PLACED_ON_NO_BY_STATUS.get(str(order.get("status")), PLACED_ON_NO_UNKNOWN)


def _join(names: Sequence[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _without_instructions(messages: list[ModelMessage]) -> list[ModelMessage]:
    """Messages to store: each request's instructions dropped (they are rebuilt every turn,
    from fresh state, and would otherwise copy the whole system prompt into every row)."""
    return [
        dataclasses.replace(m, instructions=None) if isinstance(m, ModelRequest) else m
        for m in messages
    ]


def _finished_steps(messages: list[ModelMessage]) -> list[ModelMessage]:
    """A broken-off run's messages without the reply it broke off in: they end with what the
    model was to answer (the user's message, or its tools' results)."""
    end = len(messages)
    while end and isinstance(messages[end - 1], ModelResponse):
        end -= 1
    return messages[:end]


def language_hint(intent: Intent) -> str | None:
    """The models drift into Hinglish over Indian dish and city names, whatever the rules say."""
    if intent.language == "english":
        return ENGLISH_HINT
    if intent.language == "hindi":
        return "The user wrote in Hindi. Reply in simple Hindi, in Devanagari."
    if intent.language == "hinglish":
        return "The user wrote in Hinglish. Reply in Hinglish, not in English."
    return None


def _asked_what(turns: Iterable[list[dict[str, Any]]]) -> bool:
    """Whether WHAT_QUESTION was asked in `turns` (newest first) since the last order."""
    for parts in turns:
        if any(p.get("type") == "order" for p in parts):
            return False
        if any(p.get("question") == WHAT_QUESTION for p in parts):
            return True
    return False


def _offered_dishes(turns: Iterable[list[dict[str, Any]]]) -> bool:
    """Whether a tool listed dishes in `turns` (newest first) since the last order. Given the
    turns the model still sees whole, so "it" has something to point at."""
    for parts in turns:
        if any(p.get("type") == "order" for p in parts):
            return False
        if any(
            p.get("type") == "tool_end" and p.get("ok") is True and p.get("name") in OFFERING_TOOLS
            for p in parts
        ):
            return True
    return False


def _standing_brief(turns_: Iterable[tuple[list[dict[str, Any]], Any]]) -> Brief:
    """The newest brief of `turns_` (parts and stored brief, newest first) since the last order.
    One in a turn that failed or was cut off counts: the user did say it."""
    for parts, brief in turns_:
        if any(p.get("type") == "order" for p in parts):
            return Brief()
        if brief is not None:
            kept = Brief.from_stored(brief)
            cleared = any(
                p.get("type") == "tool_end" and p.get("name") == "clear_cart" and p.get("ok")
                for p in parts
            )
            return after_clearing(kept) if cleared and not _goes_on(parts) else kept
    return Brief()


def _goes_on(parts: list[dict[str, Any]]) -> bool:
    """Whether the turn filled the cart again after emptying it."""
    return any(p.get("type") == "preview" for p in parts)


@dataclass
class _Previous:
    """What the turn needs from the one before it, read from its stored parts."""

    parts: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    brief: Brief = field(default_factory=Brief)  # as of the last message, since the last order
    asked_what: bool = False  # WHAT_QUESTION was asked in this chat since the last order
    offered_dishes: bool = False  # see `_offered_dishes`

    @property
    def asked(self) -> bool:
        """Genie's last words were a question or an offer, its own or the model's, other than
        about a preview (yes and no answer that one)."""
        if any(p.get("type") == "clarify" for p in self.parts):
            return True
        text = self.assistant_text.rstrip()
        last_sentence = re.split(r"(?<=[.!?])\s", text)[-1]
        return self.preview is None and (
            text.endswith("?") or _OFFER.search(last_sentence) is not None
        )

    @property
    def last_question(self) -> str:
        asked = re.findall(r"[^.!?\n\u0964]*\?", self.assistant_text)
        return asked[-1].strip() if asked else ""

    @property
    def preview(self) -> dict[str, Any] | None:
        previews = [p for p in self.parts if p.get("type") == "preview"]
        data = previews[-1].get("preview") if previews else None
        return data if isinstance(data, dict) else None

    @property
    def shown(self) -> str | None:
        """The confirmation id of the last preview shown, if any."""
        data = self.preview
        value = data.get("confirmation_id") if data is not None else None
        return value if isinstance(value, str) else None

    @property
    def asked_again(self) -> bool:
        """The second question an order above a limit needs was the last thing shown."""
        previews = [p for p in self.parts if p.get("type") == "preview"]
        return bool(previews) and previews[-1].get("stage") == "confirm_again"

    @property
    def assistant_text(self) -> str:
        return "".join(p["text"] for p in self.parts if p.get("type") == "text")


@dataclass
class _Snapshot:
    """The user's world at the start of the turn (or after a failed placement)."""

    profile: dict[str, Any]
    cart: dict[str, Any]
    orders: list[dict[str, Any]]
    usual: dict[str, Any] | None  # from list_orders; None when there is none or memory is off
    pending: PendingQuote | None


# --- one turn --------------------------------------------------------------------------------


class DeadlinePassed(TimeoutError):
    """The turn's deadline passed before something that must not be cut off could start."""


class _Turn:
    def __init__(
        self,
        *,
        user_id: str,
        chat_id: str,
        message: str,
        now: Callable[[], datetime],
        model: Model | None,
        intent_model: Model | None,
        sessionmaker: async_sessionmaker[AsyncSession],
        turn_id: str,
        trace_id: str,
    ) -> None:
        self.turn_id = turn_id
        self.trace = Trace(trace_id)
        self.deadline = asyncio.Timeout(None)  # `_play_out` sets the real one
        self.lost = False  # the turn is no longer this server's (see `keep_lease`)
        self.asked_text = ""  # those words, if so
        self.asked = False  # Genie's last words before this message were a question
        self.stopped = False  # the user asked for no more of it (`stop_turn`)
        self.placing = False  # an order is being placed: that is never cut off
        self.over = False  # the reply is whole, and only has to be stored
        self.unanswered = False  # place_order gave no answer; the user is told what is known
        self.user_id = user_id
        self.chat_id = chat_id
        self.message = message
        self.now = now
        self.model = model
        self.intent_model = intent_model
        self.maker = sessionmaker
        self.events: list[dict[str, Any]] = []
        self.usage = RunUsage()
        self.tool_names: list[str] = []
        self.model_name: str | None = None
        self.served: list[str] = []  # models that answered, in order (see `served_models`)
        self._served_from = 0  # where `served` starts for `model_name`
        self.model_messages: list[ModelMessage] | None = None  # set when the model ran clean
        self.history: list[ModelMessage] = []
        self.started = time.perf_counter()
        self.first_text_ms: int | None = None

    # -- its time and its lease

    def _hold_deadline(self) -> float | None:
        """Set the deadline aside, for a call that must not be cut off. Raises DeadlinePassed
        if it has passed. Returns it, for `_resume_deadline`."""
        when = self.deadline.when()
        if when is not None and when <= asyncio.get_running_loop().time():
            raise DeadlinePassed
        self.deadline.reschedule(None)
        return when

    def _resume_deadline(self, when: float | None) -> None:
        now = asyncio.get_running_loop().time()
        if self.lost:
            self.deadline.reschedule(now)
        elif when is not None:
            self.deadline.reschedule(max(when, now + WRAP_UP_SECONDS))

    async def keep_lease(self) -> None:
        """Renew the turn's lease until cancelled. If the turn is no longer ours (it was marked
        interrupted while this server stalled, or its chat was deleted), end it, as the deadline
        would: at once, or once an order being placed has its answer."""
        while True:
            await asyncio.sleep(turns.RENEW_SECONDS)
            try:
                async with self.maker() as session:
                    ours = await turns.renew(session, self.turn_id, self.trace.as_json())
            except Exception:
                logger.exception("could not renew a Genie turn's lease")
                continue
            if not ours:
                break
        self.lost = True
        if self.deadline.when() is not None:
            with contextlib.suppress(RuntimeError):  # it is already ending
                self.deadline.reschedule(asyncio.get_running_loop().time())

    @property
    def placed(self) -> bool:
        """The user has been shown an order in this turn."""
        return any(e["type"] == "order" for e in self.events)

    # -- events

    def record(self, event: dict[str, Any]) -> dict[str, Any]:
        if event["type"] == "text" and self.first_text_ms is None:
            self.first_text_ms = _ms_since(self.started)
        self.events.append(event)
        return event

    def use_model(self, model: Model) -> None:
        self.model_name = model.model_name
        self._served_from = len(self.served)

    @property
    def serving_model(self) -> str | None:
        """The model that answered the last call: under a fallback chain, the one that
        actually served it."""
        if len(self.served) > self._served_from:
            return self.served[-1]
        return self.model_name

    def usage_event(self) -> dict[str, Any]:
        return {
            "type": "usage",
            "model": self.serving_model,
            "input_tokens": self.usage.input_tokens,
            "output_tokens": self.usage.output_tokens,
            "cached_input_tokens": self.usage.cache_read_tokens,
            "model_calls": self.usage.requests,
            "tool_calls": list(self.tool_names),
            "ms": _ms_since(self.started),
            "ttft_ms": self.first_text_ms,
        }

    # -- loading

    async def _snapshot(self, tw: TwiggyConnection) -> _Snapshot:
        profile, cart, orders = await asyncio.gather(
            tw.call("get_profile"), tw.call("view_cart"), tw.call("list_orders")
        )
        loaded = {"get_profile": profile, "view_cart": cart, "list_orders": orders}
        for name, envelope in loaded.items():
            if envelope.get("ok") is not True:
                code = (envelope.get("error") or {}).get("code")
                raise RuntimeError(f"loading the turn's state: {name} failed ({code})")
        async with self.maker() as session:
            ctx = Ctx(session=session, user_id=self.user_id, now=self.now)
            pending = await get_pending_quote(ctx)
        return _Snapshot(
            profile=profile["profile"],
            cart=cart["cart"],
            orders=list(orders.get("orders") or []),
            usual=orders.get("usual"),
            pending=pending,
        )

    async def _previous(self) -> _Previous:
        """The previous turn's parts, and the last turns' model messages as history: the
        last two whole, older ones as plain text within a cap (`build_history`).

        A turn that was cut off is no part of the history. Right before this one, it leaves
        nothing to answer either: a yes after it answers no preview.
        """
        async with self.maker() as session:
            rows = (
                await session.execute(
                    select(
                        ChatTurn.parts,
                        ChatTurn.model_messages,
                        ChatTurn.brief,
                        ChatTurn.status,
                    )
                    .where(
                        ChatTurn.user_id == self.user_id,
                        ChatTurn.chat_id == self.chat_id,
                        ChatTurn.id != self.turn_id,
                    )
                    .order_by(ChatTurn.created_at.desc(), ChatTurn.id.desc())
                    .limit(HISTORY_TURNS)
                )
            ).all()
        ended = [row for row in rows if row.status != turns.INTERRUPTED]
        replayed: list[list[ModelMessage]] = []
        for row in reversed(ended):
            try:
                replayed.append(ModelMessagesTypeAdapter.validate_python(row.model_messages))
            except ValidationError:
                logger.warning("skipping a stored chat turn whose messages no longer load")
        self.history = build_history(replayed)
        if not rows:
            return _Previous()
        return _Previous(
            parts=list(rows[0].parts) if rows[0].status != turns.INTERRUPTED else [],
            brief=_standing_brief((r.parts, r.brief) for r in rows),
            asked_what=_asked_what(r.parts for r in rows),
            offered_dishes=_offered_dishes(r.parts for r in ended[:FULL_HISTORY_TURNS]),
        )

    # -- the turn

    async def play(self, tw: TwiggyConnection) -> AsyncIterator[dict[str, Any]]:
        snap = await self._snapshot(tw)
        prev = await self._previous()
        reply = classify_reply(self.message)
        hint: str | None = None
        brief = prev.brief
        intent: Intent | None = None

        if prev.shown is not None and reply in {"yes", "no"}:
            pending = snap.pending
            live = pending is not None and pending.confirmation_id == prev.shown
            if not live and (order_id := await self._placed_order(prev.shown)) is not None:
                async for event in self._show_placed(tw, order_id, reply):
                    yield event
                return
            if reply == "no":
                # A question: stored as a chip-less clarify so the next turn acts.
                yield ev.clarify(NOT_ORDERED, [])
                yield ev.text(NOT_ORDERED)
                return
            if pending is not None and live:
                finished = False
                async for event in self._place(tw, snap, pending, prev):
                    finished = (
                        finished
                        or event["type"] in {"order", "preview"}
                        or event.get("code") == turns.OUTCOME_UNKNOWN
                    )
                    yield event
                if finished:
                    return
            else:
                yield ev.notice("preview_stale", STALE_NOTICE)
            hint = STALE_HINT
            snap = await self._snapshot(tw)  # the model sees the cart as it is now
        else:
            running = any(o.get("status") not in {"DELIVERED", "CANCELLED"} for o in snap.orders)
            if says_stop(self.message) and not running:
                yield ev.clarify(HELD, [])
                yield ev.text(HELD_HINGLISH if self._in_hindi(prev) else HELD)
                return
            if prev.shown is not None and only_approves(self.message):
                say = SAY_YES_HINGLISH if self._in_hindi(prev) else SAY_YES
                shown = False
                async for event in self._show_total(tw, snap, brief, say=say):
                    shown = True
                    yield event
                if shown:
                    return
            if reply == "yes" and self._means_the_cart(prev, snap):
                shown = False
                async for event in self._show_total(tw, snap, brief):
                    shown = True
                    yield event
                if shown:
                    return
            hello = greeting(self.message)
            if hello is not None and prev.asked and prev.last_question:
                # "Hello??" while a question stands: they are waiting, not starting over.
                yield ev.text(prev.last_question)
                return
            if hello is not None:
                yield ev.clarify(WHAT_QUESTION, list(WHAT_CHIPS))
                yield ev.text(hello)
                return
            intent_model = self.intent_model or genie_intent_model()
            self.use_model(intent_model)
            try:
                intent = await parse_intent(
                    TracedModel(intent_model),
                    self.message,
                    cart_item_count=int(snap.cart.get("item_count") or 0),
                    last_assistant_text=prev.assistant_text,
                    standing=standing(prev.brief),
                    usage=self.usage,
                )
            except (ModelAPIError, FallbackExceptionGroup) as error:
                # Go on: an allergy in the message must be kept even if the reply fails too.
                logger.warning("no intent model answered (%s)", type(error).__name__)
                intent = unlabelled(self.message)
            if (reply != "other" or only_approves(self.message)) and self._in_hindi(prev):
                # "👍" and "ok" are in no language; the chat they answer is.
                intent = intent.model_copy(update={"language": "hinglish"})
            if only_points(self.message) and not prev.assistant_text:  # at nothing: ask
                intent = intent.model_copy(update={"has_target": False, "refers_to_previous": True})
            own = own_allergies(self.message, intent.declared_allergens)
            for_this_order = [name for name in intent.declared_allergens if name not in own]
            leave_out, unchecked = normalize_allergens(for_this_order)
            brief = await self._merge(prev, intent, leave_out)
            known = {*prev.brief.avoid, *(snap.profile.get("allergens") or [])}
            if said := self._kept_out([t for t in leave_out if t not in known], unchecked):
                yield ev.notice("kept_for_this_order", said)
            if own:
                added, profile = await self._add_allergens(own)
                if profile is not None:
                    snap.profile = profile
                    yield ev.notice(
                        "allergens_added",
                        f"I've added {_join(added)} to your allergies. "
                        "You can change this in Settings.",
                    )
            if (order_id := self._order_to_cancel(intent, snap)) is not None:
                # Emptying an empty cart and saying "done" would leave the order on its way.
                async for event in self._show_placed(tw, order_id, "no", intent.language):
                    yield event
                return
            decision = decide(
                intent,
                TurnState(
                    cart_item_count=int(snap.cart.get("item_count") or 0),
                    offered_dishes=prev.offered_dishes,
                    asked_last_turn=prev.asked,
                    has_past_orders=bool(snap.orders),
                    asked_what_before=prev.asked_what,
                    known=bool(standing(brief)),
                ),
            )
            if decision.action == "ask" and decision.question is not None:
                yield ev.clarify(decision.question, decision.chips)
                yield ev.text(decision.question)
                return
            hint = language_hint(intent)

        adds = intent is None or await self._may_add(
            prev, intent, in_cart=bool(snap.cart.get("lines"))
        )
        self.asked = prev.asked
        self.asked_text = prev.assistant_text if prev.asked else ""
        how = None if adds else SUGGEST
        if intent is not None and leaves_the_pick(
            self.message,
            offered=prev.offered_dishes,
            asked=prev.asked,
            asked_what=asks_what(prev.last_question),
        ):
            how = CHOOSE
        hint = " ".join(filter(None, (note(brief), how, reminders(self.message), hint))) or None
        async for event in self._run_model(tw, snap, hint, brief, intent, adds):
            yield event

    def _in_hindi(self, prev: _Previous) -> bool:
        """For a reply written before anything has read the language: "cancel" says nothing of
        it, but Genie's last answer does."""
        return any(_HINDI_WORDS.search(t) for t in (self.message, prev.assistant_text))

    def _means_the_cart(self, prev: _Previous, snap: _Snapshot) -> bool:
        """Whether a yes that answers no preview is a yes to ordering what is in the cart. It
        says so itself ("ok, order it"), or Genie last asked about that. A yes to anything else
        ("add the bhel puri too?") is the model's to act on."""
        if not snap.cart.get("lines"):
            return False
        if prev.asked:
            question = re.split(r"(?<=[.!?\u0964])\s", prev.assistant_text.rstrip())[-1]
            return _ABOUT_PLACING.search(question) is not None
        return says_to_order(self.message)

    async def _show_total(
        self, tw: TwiggyConnection, snap: _Snapshot, brief: Brief, *, say: str | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        """The preview again, to say yes to. Nothing is placed on a yes to words alone. Yields
        nothing if there can be none: the model then says why."""
        if cart_conflict(brief, snap.cart) is not None:
            return
        args = held_preview(brief, {}, budget=snap.profile.get("budget"))
        started = time.perf_counter()
        result = await tw.call(PREVIEW, **args)
        if result.get("ok") is not True:
            return
        call_id = new_id("srv")
        self.tool_names.append(PREVIEW)
        yield ev.tool_start(call_id, PREVIEW, args)
        yield ev.tool_end(call_id, PREVIEW, result, _ms_since(started))
        yield ev.preview("confirm", preview_data(result))
        language = "hinglish" if _HINDI_YES.search(self.message) else "english"
        yield ev.text(say or closing_line(result, [], brief, language))

    async def _restaurants(self) -> list[Restaurant]:
        async with self.maker() as session:
            return list(await session.scalars(select(Restaurant).order_by(Restaurant.id)))

    async def _may_add(self, prev: _Previous, intent: Intent, *, in_cart: bool) -> bool:
        async with self.maker() as session:
            names = await dish_names(session)
        return may_add(
            self.message,
            intent,
            read_request(self.message, await self._restaurants()),
            names=names,
            wanted=(prev.brief.dish or "").lower().split(),
            offered=prev.offered_dishes,
            asked=prev.asked,
            in_cart=in_cart,
            asked_what=asks_what(prev.last_question),
        )

    async def _dish(self, dish_id: str) -> Dish | None:
        async with self.maker() as session:
            return await session.get(Dish, dish_id)

    def _kept_out(self, tags: Sequence[str], unchecked: Sequence[str]) -> str:
        """What is said of an allergy that is not the user's own, or not said to be: it holds
        for this order, and their profile does not change."""
        said: list[str] = []
        names = _join([t.replace("_", " ") for t in tags]) if tags else ""
        if names:
            said.append(f"I'll keep {names} out of this order.")
            said.append(
                "Your own allergies stay as they are."
                if speaks_of_others(self.message)
                else f"If it's your own allergy, say \u201cI'm allergic to {names}\u201d and I'll "
                "save it."
            )
        if unchecked:
            said.append(
                f"Menus don't say which dishes have {_join(unchecked)}, so please check with the "
                "restaurant."
            )
        return " ".join(said)

    async def _merge(self, prev: _Previous, intent: Intent, leave_out: Sequence[str] = ()) -> Brief:
        """The chat's brief with this message in it, and `leave_out` (allergens), stored."""
        asked = prev.assistant_text if prev.asked else ""
        asked = "" if asked == NOT_ORDERED else asked  # an open question: a new order may follow
        brief = merge(prev.brief, self.message, intent, await self._restaurants(), asked=asked)
        if some_are_veg(self.message) and not prev.brief.diet_of_person:
            none = {"veg": prev.brief.veg, "jain": prev.brief.jain, "diet_of_person": False}
            brief = brief.model_copy(update=none)
        brief = leaving_out(brief, leave_out)
        async with self.maker() as session:
            await turns.note_brief(session, self.turn_id, brief.stored())
        return brief

    async def _placed_order(self, confirmation_id: str) -> str | None:
        """The order the shown quote placed, if it was placed (read only)."""
        async with self.maker() as session:
            ctx = Ctx(session=session, user_id=self.user_id, now=self.now)
            outcome = await get_quote_outcome(ctx, confirmation_id)
        if outcome is None or outcome.status != "consumed":
            return None
        return outcome.order_id

    def _order_to_cancel(self, intent: Intent, snap: _Snapshot) -> str | None:
        """The order that "cancel it" is about: one still on its way, when the cart is empty."""
        if snap.cart.get("lines"):
            return None
        if intent.kind != "cancel" and _CANCELS.search(self.message) is None:
            return None
        ended = {"DELIVERED", "CANCELLED"}
        return next((o["order_id"] for o in snap.orders if o.get("status") not in ended), None)

    async def _show_placed(
        self, tw: TwiggyConnection, order_id: str, reply: str, language: str | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        """The order the shown preview already placed, as the server reports it now."""
        result = await tw.call("track_order", order_id=order_id)
        order: dict[str, Any] | None = None
        if result.get("ok") is True:
            order = result["order"]
            yield ev.order(result["order"])
        else:
            code = (result.get("error") or {}).get("code")
            logger.warning("could not read back a placed order for the chat (%s)", code)
        if reply == "yes":
            yield ev.text(ALREADY_PLACED)
        elif language == "hinglish" and order is not None and order.get("cancellable") is True:
            yield ev.text(CANCEL_IT_HERE)
        else:
            yield ev.text(already_placed_on_no(order))

    async def _place(
        self, tw: TwiggyConnection, snap: _Snapshot, pending: PendingQuote, prev: _Previous
    ) -> AsyncIterator[dict[str, Any]]:
        """Place the shown, still-pending quote: the server's call, never the model's."""
        args: dict[str, Any] = {"confirmation_id": pending.confirmation_id}
        if pending.ack_challenged:
            if not prev.asked_again and prev.preview is not None:
                # Asked elsewhere: in another tab, or in an answer that never arrived. This yes
                # was to the first question, so the second is asked here too.
                yield self._ask_again(snap, prev.preview, pending.ack_reasons)
                yield ev.text(
                    over_limit_text(pending.total, pending.ack_reasons, snap.profile.get("budget"))
                )
                return
            args["acknowledged_total"] = pending.total
        self.placing = True
        call_id = new_id("srv")
        start = ev.tool_start(call_id, turns.PLACE_ORDER, args)
        # Stored first, so that an order nobody hears about can still be found.
        async with self.maker() as session:
            if not await turns.note_placement(session, self.turn_id, start):
                self.lost = True
                raise RuntimeError("the turn was ended elsewhere; nothing was placed")
        when = self._hold_deadline()
        self.tool_names.append(turns.PLACE_ORDER)
        yield start
        started = time.perf_counter()
        result = await self._call_place_order(tw, args)
        yield ev.tool_end(call_id, turns.PLACE_ORDER, result, _ms_since(started))
        if (result.get("error") or {}).get("code") == turns.OUTCOME_UNKNOWN:
            self.unanswered = True
            async for event in self._after_no_answer(tw, pending.confirmation_id):
                yield event
            self._resume_deadline(when)
            return
        self._resume_deadline(when)

        if result.get("ok") is True:
            yield ev.order(result["order"])
            yield ev.text(ALREADY_PLACED if result.get("already_placed") else ORDER_PLACED)
            return
        error = result.get("error") or {}
        if error.get("code") == "budget_ack_required" and prev.preview is not None:
            details = error.get("details") or {}
            total = details.get("total")
            total = total if isinstance(total, int) else pending.total
            # The server's reasons, not the quote's: a budget lowered since the preview adds
            # one at placement.
            reasons = details.get("reasons")
            if not (isinstance(reasons, list) and all(isinstance(r, str) for r in reasons)):
                reasons = pending.ack_reasons
            yield self._ask_again(snap, prev.preview, reasons)
            yield ev.text(over_limit_text(total, reasons, snap.profile.get("budget")))
            return
        yield ev.notice(str(error.get("code") or "order_failed"), place_failure_text(error))

    @staticmethod
    def _ask_again(
        snap: _Snapshot, preview: dict[str, Any], reasons: Sequence[str]
    ) -> dict[str, Any]:
        limit = {"reasons": list(reasons), "budget": snap.profile.get("budget")}
        return ev.preview("confirm_again", preview, limit=limit)

    async def _call_place_order(self, tw: TwiggyConnection, args: dict[str, Any]) -> dict[str, Any]:
        """The call itself. No answer, for any reason, is a result too: the order may exist."""
        try:
            async with asyncio.timeout(PLACEMENT_SECONDS):
                return await tw.call(turns.PLACE_ORDER, **args)
        except Exception:
            logger.exception("place_order gave no answer")
        error = {"code": turns.OUTCOME_UNKNOWN, "message": "place_order gave no answer."}
        return {"ok": False, "error": error, "messages": []}

    async def _after_no_answer(
        self, tw: TwiggyConnection, confirmation_id: str
    ) -> AsyncIterator[dict[str, Any]]:
        """What became of a place_order call that gave no answer: the order, if there is one by
        now, else that it is not known. Nothing says it was not placed: it still may be."""
        order_id: str | None = None
        order: dict[str, Any] | None = None
        try:
            async with asyncio.timeout(PLACEMENT_CHECK_SECONDS):
                order_id = await self._placed_order(confirmation_id)
                if order_id is not None:
                    order = (await tw.call("track_order", order_id=order_id)).get("order")
        except Exception:
            logger.exception("could not look up what became of an order")
        if order is not None:
            yield ev.order(order)
            yield ev.text(ORDER_PLACED)
        elif order_id is not None:
            yield ev.text(ORDER_PLACED_UNREAD)
        else:
            self.trace.failure = turns.OUTCOME_UNKNOWN
            words = turns.with_reference(ORDER_UNKNOWN, self.trace.id)
            yield ev.notice(turns.OUTCOME_UNKNOWN, words)

    async def _add_allergens(self, declared: list[str]) -> tuple[list[str], dict[str, Any] | None]:
        """Add the stated allergens the profile lacks; never remove one.

        Returns the names added and the new profile, or ([], None) if nothing was new. The
        profile row is locked, so a concurrent edit cannot be lost.
        """
        tracked, untracked = normalize_allergens(declared)
        async with self.maker() as session:
            ctx = Ctx(session=session, user_id=self.user_id, now=self.now)
            await session.execute(
                select(ProfileRow.user_id)
                .where(ProfileRow.user_id == self.user_id)
                .with_for_update()
            )
            current = await get_profile(ctx)
            new_tags = [t for t in tracked if t not in current.allergens]
            new_names = [n for n in untracked if n not in current.allergens_untracked]
            if not new_tags and not new_names:
                return [], None
            updated = await update_profile(
                ctx,
                allergens=[
                    *current.allergens,
                    *current.allergens_untracked,
                    *new_tags,
                    *new_names,
                ],
            )
            await session.commit()
            notify(self.user_id)
        return [t.replace("_", " ") for t in new_tags] + new_names, updated.model_dump(mode="json")

    async def _run_model(
        self,
        tw: TwiggyConnection,
        snap: _Snapshot,
        hint: str | None,
        brief: Brief,
        intent: Intent | None,
        adds: bool,
    ) -> AsyncIterator[dict[str, Any]]:
        model = self.model or genie_model()
        self.use_model(model)
        restaurants = await self._restaurants()
        said = read_request(self.message, restaurants)
        held = Held(
            brief=brief,
            restaurants=restaurants,
            budget=snap.profile.get("budget"),
            # Not for a plain question, which may be about anything. One that no model could
            # label is not known to be one.
            fill_search=intent is None or intent.kind != "question" or intent.language is None,
            dish=self._dish,
            in_cart={
                line["dish_id"]: line["quantity"]
                for line in snap.cart.get("lines") or []
                if not line.get("for_group_member")
            },
            place_numbers=frozenset(
                number
                for place in (said.named, brief.restaurant)
                if place is not None
                for number in re.findall(r"\d+", place.name)
            ),
            cart_from=(snap.cart.get("restaurant") or {}).get("id"),
            reorders=intent is None or intent.kind == "reorder" or asks_again(self.message),
            turned_down=turns_down_an_offer(self.message, asked=self.asked_text),
            edits=intent is not None
            and intent.kind in {"edit_cart", "cancel"}
            and not keeps_it(self.message)
            and not turns_down_an_offer(self.message, asked=self.asked_text),
            may_replace=may_replace(self.message, asked=self.asked_text),
            spares=lambda dish: spared_by(self.message, said.groups, dish),
            adds_more=lambda dish: adds_more(self.message, dish),
            may_add=adds,
            may_lock=may_lock(self.message, asked=self.asked),
        )
        tools = genie_tools(tw.toolset, call=tw.call, held=held, trace=self.trace)
        language = intent.language if intent is not None else None

        city = str(snap.profile.get("city") or "your city")

        def last_line(said: str) -> str | None:
            done = tools.progress
            if done.previewed is None:
                if done.asked_twice and not adds and done.found is not None:
                    # It has nothing to add with, and looks for the same again instead of asking.
                    return offer_found(
                        done.found_by, done.found, at_most=brief.max_price, language=language
                    )
                if done.tracked is None or intent is None or intent.kind != "track":
                    return None
                return status_line(done.tracked, self.now(), language)
            missed = missed_note(done.missed, self.message, language)
            owed = swap_note(done.first_search, f"{said} {done.note}", city=city)
            return closing_line(done.previewed, [owed or missed, done.note], brief, language)

        closing = Closing(TracedModel(model), last_line)
        prompt = build_system_prompt(
            profile=snap.profile,
            cart=snap.cart,
            pending=snap.pending.model_dump() if snap.pending is not None else None,
            last_order=snap.orders[0] if snap.orders else None,
            usual=snap.usual,
            now=self.now(),
            hint=hint,
        )
        usage = RunUsage()  # of every attempt, so the call limit holds for the whole turn
        finished: list[ModelMessage] = []  # this turn's messages before the last break
        breaks = corrections = 0
        asides: list[ModelMessage] = []  # what only this turn's model is to read
        try:
            while True:
                async with _agent.run_stream_events(
                    None if finished else self.message,
                    model=closing,
                    instructions=prompt,
                    message_history=[*self.history, *finished] or None,
                    usage=usage,
                    usage_limits=UsageLimits(request_limit=MODEL_CALL_LIMIT),
                    toolsets=[tools],
                ) as run:
                    try:
                        async for event in run:
                            for out in self._translate(event, tools):
                                yield out
                        claim = self._false_claim(tools, intent, snap)
                        if claim is None:
                            break
                        logger.info("a Genie reply claimed what it had not done (%s)", claim)
                        if corrections >= MAX_CORRECTIONS:
                            yield ev.retract()
                            if intent is not None and intent.kind == "checkout":
                                shown = False
                                async for out in self._show_total(tw, snap, brief):
                                    shown = True
                                    yield out
                                if shown:
                                    return
                            cart = (await tw.call("view_cart")).get("cart") or snap.cart
                            yield ev.text(plain_truth(claim, cart, language))
                            return  # what is stored is what the user saw
                        corrections += 1
                        aside = ModelRequest(parts=[UserPromptPart(CORRECTIONS[claim])])
                        asides.append(aside)
                        finished += [*_finished_steps(run.new_messages()), aside]
                    except ModelAPIError as error:
                        # Before a reply starts, the fallback chain deals with trouble; this
                        # one broke off partway. Go on from the last finished step.
                        breaks += 1
                        if breaks > MAX_BROKEN_REPLIES or not should_fall_back(error):
                            raise
                        finished += _finished_steps(run.new_messages())
                if self.events and self.events[-1]["type"] == ev.TEXT:
                    yield ev.retract()
            whole = [m for m in (*finished, *run.new_messages()) if m not in asides]
            self.model_messages = _without_instructions(whole)
        except UsageLimitExceeded:
            logger.info("a Genie turn reached the limit of %d model calls", MODEL_CALL_LIMIT)
            yield ev.notice("turn_limit", TURN_LIMIT_NOTICE)
        except (ModelAPIError, FallbackExceptionGroup) as error:
            # No model answers any more. What the tools did so far still stands, so go on from
            # there instead of telling the user to start again.
            words = await self._without_a_model(tw, tools, brief, language)
            if words is None:
                raise
            logger.warning("no model finished a Genie turn (%s); code did", type(error).__name__)
            if self.events and self.events[-1]["type"] == ev.TEXT:
                yield ev.retract()
            yield ev.text(words)
        finally:
            usage.requests -= closing.wrote
            self.usage.incr(usage)

    async def _without_a_model(
        self, tw: TwiggyConnection, tools: GenieTools, brief: Brief, language: str | None
    ) -> str | None:
        """How code ends a turn that every model gave up on; None if the tools did nothing yet."""
        if tools.progress.done.tools & (ADDERS | REMOVERS):
            seen = await tw.call("view_cart")
            return ask_to_order(seen.get("cart") or {}, language)
        for event in reversed(self.events):
            if (
                event["type"] == "tool_end"
                and event["ok"]
                and event["name"] in OFFERING_TOOLS
                and (
                    words := offer_found(
                        event["name"],
                        event["result"],
                        at_most=brief.max_price,
                        language=language,
                    )
                )
            ):
                return words
        return None

    def _false_claim(
        self, tools: GenieTools, intent: Intent | None, snap: _Snapshot
    ) -> Claim | None:
        """What the reply claims that this turn did not do, if it ends without a preview."""
        if tools.progress.previewed is not None:
            return None
        said = "".join(p["text"] for p in ev.fold_parts(self.events) if p["type"] == "text")
        done = tools.progress.done
        about_an_order = intent is not None and intent.kind in {"track", "cancel", "question"}
        running = any(o.get("status") not in {"DELIVERED", "CANCELLED"} for o in snap.orders)
        done = dataclasses.replace(
            done, order_running=(running and about_an_order) or "track_order" in done.tools
        )
        return false_claim(said, done)

    def _translate(self, event: Any, tools: GenieTools) -> Iterator[dict[str, Any]]:
        """Stream events for one agent event (most produce none)."""
        if isinstance(event, PartStartEvent) and isinstance(event.part, TextPart):
            if event.part.content:
                yield ev.text(event.part.content)
        elif isinstance(event, PartDeltaEvent) and isinstance(event.delta, TextPartDelta):
            if event.delta.content_delta:
                yield ev.text(event.delta.content_delta)
        elif isinstance(event, FunctionToolCallEvent):
            name = event.part.tool_name
            if name == DRAFT_ORDER:  # shown as the calls it makes, once it has made them
                return
            try:
                args = event.part.args_as_dict()
            except Exception:  # args the model sent that are not a JSON object
                args = {}
            self.tool_names.append(name)
            yield ev.tool_start(event.tool_call_id, name, args)
        elif isinstance(event, FunctionToolResultEvent):
            name = event.part.tool_name
            steps = tools.progress.steps.pop(event.tool_call_id, None)
            if steps is None:  # bounced before reaching the server (unknown tool, bad args)
                self.trace.tool(name, 0, "invalid_call")
                if name == DRAFT_ORDER:
                    return
                error = {"code": "invalid_call", "message": str(event.part.content)}
                result = {"ok": False, "error": error, "messages": []}
                steps = [Step(event.tool_call_id, name, {}, result, 0)]
            for step in steps:
                if name == DRAFT_ORDER:
                    self.tool_names.append(step.name)
                    yield ev.tool_start(step.id, step.name, step.args)
                yield ev.tool_end(step.id, step.name, step.result, step.ms)
                if step.name == PREVIEW and step.result.get("ok") is True:
                    yield ev.preview("confirm", preview_data(step.result))

    def unfinished_calls(self) -> list[dict[str, Any]]:
        """An end for each tool call that was cut off, so that none is left running."""
        ended = {e["id"] for e in self.events if e["type"] == "tool_end"}
        error = {"code": turns.STOPPED, "message": "Stopped.", "details": {}}
        result: dict[str, Any] = {"ok": False, "error": error, "messages": []}
        return [
            ev.tool_end(e["id"], e["name"], result, 0)
            for e in self.events
            if e["type"] == "tool_start" and e["id"] not in ended
        ]

    # -- storing

    def _messages_to_store(self) -> list[ModelMessage]:
        if self.model_messages is not None:
            return self.model_messages
        # The model did not run, or did not finish: keep what the user saw, so later turns
        # still read "make it two" against the question that was asked.
        reply = "".join(e["delta"] for e in self.events if e["type"] == "text") or NO_REPLY
        return [
            ModelRequest(parts=[UserPromptPart(self.message)]),
            ModelResponse(parts=[TextPart(reply)]),
        ]

    async def save(self, status: str) -> None:
        async with self.maker() as session:
            if status == turns.INTERRUPTED:
                await turns.interrupt(session, self.turn_id, self.trace.as_json())
                return
            await turns.finish(
                session,
                self.turn_id,
                status=status,
                parts=ev.fold_parts(self.events),
                model_messages=ModelMessagesTypeAdapter.dump_python(
                    self._messages_to_store(), mode="json"
                ),
                trace=self.trace.as_json(),
            )


async def _play_out(turn: _Turn, emit: Callable[[dict[str, Any]], None]) -> str:
    """Play the turn to its end, whatever happens, and return the status it ended with.

    It gets TURN_DEADLINE_SECONDS in all; past it, it ends with the generic error like any
    other failed turn. Once the user has been shown the order they placed, or told that it is
    not known whether it went through, no later trouble is reported: "try again" is the one
    thing they must not be told.
    """
    turn.deadline = asyncio.timeout(TURN_DEADLINE_SECONDS)
    try:
        async with turn.deadline:
            with served_models(turn.served), model_calls_into(turn.trace.model_calls):
                async with connect_twiggy(turn.user_id, turn.now, turn.trace) as tw:
                    async for event in turn.play(tw):
                        emit(turn.record(event))
    except asyncio.CancelledError:  # only `finish_running` and `stop_turn` cancel a turn
        if turn.stopped:
            for call in turn.unfinished_calls():
                emit(turn.record(call))
            emit(turn.record(ev.notice(turns.STOPPED, STOPPED_NOTICE)))
            return turns.DONE
        logger.warning("a Genie turn was cut off: the server is stopping")
        turn.trace.failure = turns.SERVER_STOPPED
        if turn.placed:
            return turns.DONE
        turn.events.clear()  # what a cut-off reply had said so far is not kept, or spoken
        emit(turn.record(turns.interrupted_notice(turn.trace.id)))
        return turns.INTERRUPTED
    except Exception as error:
        if turn.lost:
            logger.warning("a Genie turn was ended elsewhere")
            turn.trace.failure = "ended_elsewhere"
        elif turn.deadline.expired() or isinstance(error, DeadlinePassed):
            logger.warning("a Genie turn passed its %.0f s deadline", TURN_DEADLINE_SECONDS)
            turn.trace.failure = "deadline"
        else:
            logger.exception("a Genie turn failed")
            turn.trace.failure = failure_kind(error)
        if turn.placed:
            return turns.DONE
        if not turn.unanswered:
            emit(turn.record(ev.error(turns.with_reference(GENERIC_ERROR, turn.trace.id))))
        return turns.FAILED
    return turns.FAILED if turn.trace.failure is not None else turns.DONE


async def _drive(
    turn: _Turn, emit: Callable[[dict[str, Any]], None], *, voice: bool = False
) -> None:
    """Play the turn and store it; `done` is always the last event.

    With `voice`, one `speech` event comes just before `done`, derived from the turn's
    parts; it is not recorded, so it is never stored.
    """
    with log_as(turn.trace.id):
        lease = asyncio.create_task(turn.keep_lease())
        try:
            status = await _play_out(turn, emit)
            turn.over = True
            lease.cancel()
            if turn.serving_model is not None:
                logger.info("a Genie turn was served by %s", turn.serving_model)
            emit(turn.record(turn.usage_event()))
            try:
                await turn.save(status)
            except Exception:
                logger.exception("could not store a Genie turn")
            logger.info("a Genie turn ended: %s", status)
        finally:
            lease.cancel()
            if voice:
                try:
                    said = spoken_text(ev.fold_parts(turn.events))
                except Exception:
                    logger.exception("could not build the spoken reply")
                    said = ERROR_SPEECH
                emit(ev.speech(said))
            emit(ev.done())


async def finish_running(seconds: float) -> None:
    """For a server that is stopping: give running turns up to `seconds` to end, then cut off
    the rest, each stored as interrupted."""
    if _running:
        await asyncio.wait(_tasks(), timeout=seconds)
    if cut_off := _tasks():
        for task in cut_off:
            task.cancel()
        await asyncio.wait(cut_off, timeout=CUT_OFF_SECONDS)


def _tasks() -> list[asyncio.Task[None]]:
    return [task for _, task in _running.values()]


def stop_turn(turn_id: str) -> Literal["stopped", "placing", "elsewhere"]:
    """End a running reply because the user asked to. What it said so far is kept, and so is
    what it put in the cart. "placing": it is placing the order the user said yes to, which is
    left to finish. "elsewhere": no turn of this server's has that id."""
    found = _running.get(turn_id)
    if found is None:
        return "elsewhere"
    turn, task = found
    if turn.placing:
        return "placing"
    if not (turn.stopped or turn.over):
        turn.stopped = True
        task.cancel()
    return "stopped"


def run_turn(
    *,
    user_id: str,
    chat_id: str,
    turn_id: str,
    trace_id: str,
    message: str,
    now: Callable[[], datetime],
    model: Model | None = None,
    intent_model: Model | None = None,
    sessionmaker: async_sessionmaker[AsyncSession] | None = None,
    voice: bool = False,
) -> AsyncIterator[dict[str, Any]]:
    """Play the turn `turn_id` of `chat_id`, stored by `turns.begin`, for `user_id`. Its events
    come from the iterator this returns, `done` last (`speech` just before it when `voice`).

    The turn starts now, in its own task, so a client that disconnects does not cut it short:
    an order being placed is placed, and the turn is stored either way.
    `model` and `intent_model` default to the GENIE_MODEL and GENIE_INTENT_MODEL settings,
    each with its fallback; `sessionmaker` to DATABASE_URL's.
    """
    turn = _Turn(
        user_id=user_id,
        chat_id=chat_id,
        message=message,
        now=now,
        model=model,
        intent_model=intent_model,
        sessionmaker=sessionmaker if sessionmaker is not None else get_sessionmaker(),
        turn_id=turn_id,
        trace_id=trace_id,
    )
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    task = asyncio.create_task(_drive(turn, queue.put_nowait, voice=voice))
    _running[turn_id] = (turn, task)
    task.add_done_callback(lambda _: _running.pop(turn_id, None))

    async def events() -> AsyncIterator[dict[str, Any]]:
        while True:
            event = await queue.get()
            yield event
            if event["type"] == "done":
                return

    return events()
