"""The model's tools, held to what the user asked for, and how a turn ends after a preview.

The model gets the MCP server's tools, less the ones that place or cancel an order, and
`draft_order`: put these dishes in the cart and show the preview, as one step. Behind it are
ordinary `add_to_cart` and `preview_order` calls to the server, each checked, recorded and
shown to the user as if the model had made it. It saves two model calls an order.

Every call passes `Held` first, which applies the chat's `Brief`: the first search is given
what the model left out, a dish that is not what was asked for is refused before it reaches
the cart, and the user's limit goes with every preview. The refusal reads like the server's
own, so the model explains it like one. What is checked is what is sent: the server also takes
a dish's id as `id` or `item_id`, so its own reader of arguments is used here.

Once a preview is on screen there is nothing left for the model to decide, so `Closing` ends
the turn with a line written by code (`closing_line`) instead of asking the model for one.
"""

import dataclasses
import json
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any

from pydantic import BaseModel, Field, ValidationError
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    ModelResponseStreamEvent,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models import Model, ModelRequestParameters, StreamedResponse
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import ModelSettings
from pydantic_ai.toolsets import (
    AbstractToolset,
    CombinedToolset,
    FunctionToolset,
    ToolsetTool,
    WrapperToolset,
)

from twiggy.db.models import Dish, Restaurant
from twiggy.genie.brief import Brief, cart_conflict, dish_conflict, filled_search, held_preview
from twiggy.genie.choice import SUGGEST
from twiggy.genie.claims import Done, says_ordered
from twiggy.genie.mcp_client import MODEL_HIDDEN_TOOLS
from twiggy.genie.tracing import Trace, ms_since
from twiggy.mcp.tools import TOOLS_BY_NAME, AddToCartInput, UpdateCartItemInput

type Call = Callable[..., Awaitable[dict[str, Any]]]
type Envelope = dict[str, Any]

DRAFT_ORDER = "draft_order"
LOCK_GROUP = "lock_group_order"
ADDING = frozenset({DRAFT_ORDER, "add_to_cart", "reorder"})  # they put dishes in the cart
PREVIEW = "preview_order"
ADD = "add_to_cart"
SEARCH = "search_restaurants"
LOOKUPS = frozenset({SEARCH, "get_menu"})
IDEAS = "get_suggestions"
MAX_DRAFT_DISHES = 10
MAX_NOTE = 240
# These leave the preview on screen as it was.
READ_ONLY = frozenset(
    {
        "search_restaurants",
        "get_menu",
        "view_cart",
        "get_profile",
        "list_orders",
        "track_order",
        "get_suggestions",
        "get_group_order",
    }
)

# What the model reads in place of preview_order's own next_step, which names place_order.
PREVIEW_NEXT_STEP = (
    "The app shows this preview to the user as a card and asks them to confirm it. The user "
    "confirms by typing yes, and the app places the order."
)

OVER_LIMIT = (
    "Everything is still in the cart and nothing was previewed. Tell the user the total, and ask "
    "one question: whether that total is fine. You may add what could be left out to stay under."
)


SPICE_WORDS = ("not spicy", "mild", "medium", "spicy", "very spicy", "very spicy")


def _in_words(value: Any) -> Any:
    """`value` with each dish's spice level in words too: given only a 2, a model has told
    someone who cannot eat spicy food that the dish is mild."""
    if isinstance(value, list):
        return [_in_words(v) for v in value]
    if not isinstance(value, dict):
        return value
    said = {k: _in_words(v) for k, v in value.items()}
    level = value.get("spice_level")
    if isinstance(level, int) and 0 <= level < len(SPICE_WORDS):
        said["spice"] = SPICE_WORDS[level]
    return said


def for_model(name: str, result: Envelope) -> Envelope:
    """What the model is shown of a tool result: a preview without its confirmation id.

    The model cannot place orders, so it has no use for the id, and the next_step that
    tells a client to call place_order is replaced. Everything else is passed as is.
    """
    result = _in_words(result)
    if name == SEARCH and any(
        m.get("code") == "no_match_in_city" for m in result.get("messages") or []
    ):
        # Nothing is sent from another city, and a model shown those dishes offers them.
        return {**result, "restaurants": []}
    if name != PREVIEW:
        return result
    if result.get("ok") is not True:
        error = result.get("error") or {}
        if error.get("code") != "over_request_budget":
            return result
        return {**result, "error": {**error, "message": f"{error.get('message')} {OVER_LIMIT}"}}
    shown = {k: v for k, v in result.items() if k != "confirmation_id"}
    shown["next_step"] = PREVIEW_NEXT_STEP
    return shown


# --- holding a call to the brief --------------------------------------------------------------


def _refused(message: str) -> Envelope:
    error = {"code": "not_as_asked", "message": message, "details": {}}
    return {"ok": False, "error": error, "messages": []}


TURNED_DOWN = (
    "They only turned down what you last offered. Their cart stays as it is, so do not ask about "
    "clearing it. Say it is dropped, and ask whether to order what is in the cart."
)


def _keeps_cart(turned_down: bool = False) -> Envelope:
    error = {
        "code": "cart_kept",
        "message": TURNED_DOWN
        if turned_down
        else "The user's cart has dishes they chose, and they have not agreed to lose them. "
        "Nothing was changed. Ask one question that names both: replace what is in the cart with "
        "this, or keep it?",
        "details": {},
    }
    return {"ok": False, "error": error, "messages": []}


def _found_already() -> Envelope:
    error = {
        "code": "same_search",
        "message": "You made this very search in this reply already, and it gives the same. "
        "Answer the user now, from what it found.",
        "details": {},
    }
    return {"ok": False, "error": error, "messages": []}


def _as_the_server_reads(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """`args` under the tool's own names. What the tool does not take is still sent, since the
    server's answer says that it was ignored; so is what the server will refuse."""
    tool = TOOLS_BY_NAME[name].input
    try:
        read = tool.named(args)
        return {**{k: v for k, v in args.items() if not tool.named({k: v})}, **read}
    except ValueError:  # one limit sent twice, with different values
        return args


@dataclass
class Held:
    """The chat's brief, applied to the model's calls of one turn."""

    brief: Brief = field(default_factory=Brief)
    restaurants: Sequence[Restaurant] = ()
    budget: int | None = None  # the profile's
    fill_search: bool = True  # not for a plain question, which may be about anything
    dish: Callable[[str], Awaitable[Dish | None]] | None = None
    may_lock: bool = True  # close the group order, which moves its dishes into the cart
    in_cart: Mapping[str, int] = field(default_factory=dict[str, int])  # dish id: how many
    place_numbers: frozenset[str] = frozenset()  # in the names of the places asked for
    cart_from: str | None = None  # the restaurant whose dishes are in the cart
    reorders: bool = True  # the user asked for a past order, which takes the cart's place
    turned_down: bool = False  # the message only waves away what Genie offered
    edits: bool = True  # the message changes what is in the cart
    may_replace: bool = True  # the user agreed to lose them for another restaurant's
    # A dish that the message names without the "veg" it gives another one.
    spares: Callable[[str], bool] = lambda _: False
    adds_more: Callable[[str], bool] = lambda _: True  # "one more of" the dish of this name
    may_add: bool = True  # False: the user has not said which dish (`choice`)
    _searched: bool = False

    def _empties(self, name: str, args: dict[str, Any]) -> bool:
        """Whether the call takes something out of a cart that has something in it."""
        if not self.in_cart:
            return False
        if name == "update_cart_item":
            try:
                return UpdateCartItemInput.model_validate(args).quantity == 0
            except ValidationError:
                return False  # the server refuses it, by the same rules
        return name == "clear_cart" or (name == "reorder" and not self.reorders)

    def without_avoided(self, name: str, result: Envelope) -> Envelope:
        """A search, menu or list of ideas without the dishes this order must not have, which
        neither the model nor the user's cards then offer."""
        if not self.brief.avoid or name not in LOOKUPS | {IDEAS}:
            return result
        avoid = set(self.brief.avoid)

        def safe(dishes: list[dict[str, Any]]) -> list[dict[str, Any]]:
            return [dish for dish in dishes if not avoid & set(dish.get("allergens") or [])]

        out = dict(result)
        dropped = 0
        for key in ("dishes", "similar_in_city"):
            if isinstance(listed := out.get(key), list):
                out[key] = safe(listed)
                dropped += len(listed) - len(out[key])
        for key, inner in (("restaurants", "matching_dishes"), ("suggestions", "dishes")):
            if not isinstance(groups := out.get(key), list):
                continue
            out[key] = []
            for group in groups:
                listed = group.get(inner) or []
                left = safe(listed)
                dropped += len(listed) - len(left)
                if left or not listed:
                    out[key].append({**group, inner: left})
        if not dropped:
            return result
        note = {
            "code": "left_out_for_this_order",
            "severity": "info",
            "content": f"{dropped} dishes with {' or '.join(sorted(avoid)).replace('_', ' ')} were "
            "left out: the user asked for none of that in this order.",
        }
        out["messages"] = [note, *(out.get("messages") or [])]
        return out

    async def check(
        self, call: Call, name: str, args: dict[str, Any]
    ) -> tuple[dict[str, Any], Envelope | None]:
        """The arguments to send, and a refusal if the call must not be made."""
        if name in (SEARCH, ADD, PREVIEW):
            args = _as_the_server_reads(name, args)
        # "From Chaat House 49" is where, not how much.
        if self.brief.max_price is None and str(args.get("max_price")) in self.place_numbers:
            args = {k: v for k, v in args.items() if k != "max_price"}
        if name == SEARCH:
            first, self._searched = not self._searched, True
            # Only the first: with nothing found, the model may look wider for what to offer.
            if first and self.fill_search:
                return filled_search(self.brief, args, self.restaurants), None
            # Never wider than this, though.
            return filled_search(Brief(avoid=self.brief.avoid), args, self.restaurants), None
        elif name == LOCK_GROUP and not self.may_lock:
            return args, _refused("Ask the user whether to close the group order first.")
        elif name == LOCK_GROUP and args.get("replace_cart") and not self.may_replace:
            args = {**args, "replace_cart": False}  # the server then says what would be lost
        elif name in ADDING and not self.may_add:
            return args, _refused(SUGGEST)
        elif name == ADD and self.dish is not None:
            try:
                dish_id = AddToCartInput.model_validate(args).dish_id
            except ValidationError:
                return args, None  # the server refuses it, by the same rules
            dish = await self.dish(dish_id)
            if dish is None:
                return args, _refused(f"There is no dish {dish_id}. Search for it first.")
            if (
                conflict := dish_conflict(
                    self.brief, dish, in_cart=dish_id in self.in_cart or self.spares(dish.name)
                )
            ) is not None:
                return args, _refused(conflict)
            if args.get("replace_cart") and self.in_cart and not self.may_replace:
                if dish.restaurant_id != self.cart_from:
                    return args, _keeps_cart()
                args = {**args, "replace_cart": False}
        elif self._empties(name, args) and not (self.may_replace or self.edits):
            return args, _keeps_cart(self.turned_down)
        elif name == PREVIEW:
            b = self.brief
            if b.restaurant is not None or b.not_from or b.avoid or b.min_total is not None:
                seen = await call("view_cart")
                cart = seen.get("cart")
                if seen.get("ok") is not True or not isinstance(cart, dict):
                    return args, _refused("The cart could not be read. Try the preview again.")
                if (conflict := cart_conflict(self.brief, cart)) is not None:
                    return args, _refused(conflict)
            return held_preview(self.brief, args, budget=self.budget), None
        return args, None


# --- the toolset ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Step:
    """One call to the server, as the user is shown it."""

    id: str
    name: str
    args: dict[str, Any]
    result: Envelope
    ms: int


@dataclass
class Progress:
    """What a turn's calls have come to so far. In an object of its own because pydantic-ai
    works on copies of a toolset."""

    steps: dict[str, list[Step]] = field(default_factory=dict[str, list[Step]])  # not shown yet
    previewed: Envelope | None = None  # the preview on screen, if nothing has changed since
    note: str = ""  # the model's own words to go with it
    done: Done = field(default_factory=Done)
    found: Envelope | None = None  # what the last search or menu gave
    found_by: str = ""
    missed: list[str] = field(default_factory=list[str])  # looked for, and not found
    asked_twice: bool = False  # the same search came again: the model is going in circles
    looked_up: set[str] = field(default_factory=set[str])
    tracked: Envelope | None = None  # the order as track_order last read it
    first_search: tuple[dict[str, Any], Envelope] | None = None  # as the model asked for it


class DraftDish(BaseModel):
    dish_id: str = Field(description="Dish id from a search or a menu, e.g. 'D0001'.")
    quantity: int = Field(1, description="How many, 1-20. Default 1.")


@dataclass
class GenieTools(WrapperToolset[Any]):
    """The model's tools: every result kept for the stream, the model shown `for_model`.

    A tool that refuses (`ok: false`) is returned as a result, not raised, so the model
    explains it instead of spending its retry budget on it.
    """

    call: Call = field(kw_only=True)
    held: Held = field(default_factory=Held, kw_only=True)
    trace: Trace | None = field(default=None, kw_only=True)
    progress: Progress = field(default_factory=Progress, kw_only=True)

    async def get_tools(self, ctx: RunContext[Any]) -> dict[str, ToolsetTool[Any]]:
        """Every tool as a `sequential` barrier, so one step's calls run one at a time in the
        model's order (pydantic-ai runs them in parallel otherwise, racing on the cart)."""
        tools = await super().get_tools(ctx)
        if not self.held.may_lock:
            tools = {name: tool for name, tool in tools.items() if name != LOCK_GROUP}
        if not self.held.may_add:
            tools = {name: tool for name, tool in tools.items() if name not in ADDING}
        return {
            name: dataclasses.replace(
                tool, tool_def=dataclasses.replace(tool.tool_def, sequential=True)
            )
            for name, tool in tools.items()
        }

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[Any], tool: ToolsetTool[Any]
    ) -> Any:
        if name in MODEL_HIDDEN_TOOLS:  # never listed, so never reached; refuse regardless
            raise ModelRetry(f"Unknown tool name: {name!r}.")
        if name == DRAFT_ORDER:
            return await self._draft(ctx.tool_call_id or name, **tool_args)
        return for_model(name, await self._step(ctx.tool_call_id or name, name, tool_args))

    async def _step(
        self, call_id: str, name: str, args: dict[str, Any], *, of: str | None = None
    ) -> Envelope:
        started = time.perf_counter()
        asked = args
        args, refusal = await self.held.check(self.call, name, args)
        if name in LOOKUPS and refusal is None:
            this = f"{name} {json.dumps(args, sort_keys=True, default=str)}"
            if this in self.progress.looked_up:
                self.progress.asked_twice = True
                refusal = _found_already()
            self.progress.looked_up.add(this)
        if refusal is not None and self.trace is not None:
            self.trace.tool(name, ms_since(started), str(refusal["error"]["code"]))
        result = (
            refusal
            if refusal is not None
            else self.held.without_avoided(name, await self.call(name, **args))
        )
        step = Step(call_id, name, args, result, ms_since(started))
        self.progress.steps.setdefault(of or call_id, []).append(step)
        if name == SEARCH and self.progress.first_search is None:
            self.progress.first_search = (asked, result)
        if result.get("ok") is True:
            if name in LOOKUPS:
                self.progress.found, self.progress.found_by = result, name
                looked_for = " ".join(str(args.get("query") or "").lower().split())
                if looked_for and not (result.get("restaurants") or result.get("dishes")):
                    self.progress.missed.append(looked_for)
            if name == "track_order":
                self.progress.tracked = result.get("order")
            done = self.progress.done
            self.progress.done = dataclasses.replace(
                done,
                tools=done.tools | {name},
                replaced=done.replaced or args.get("replace_cart") is True,
            )
        if name not in READ_ONLY:
            shown = name == PREVIEW and result.get("ok") is True
            self.progress.previewed, self.progress.note = (result if shown else None), ""
        return result

    async def _draft(
        self, call_id: str, dishes: list[DraftDish], replace_cart: bool = False, note: str = ""
    ) -> Envelope:
        for i, dish in enumerate(dishes):
            if not replace_cart and await self._is_there(call_id, i, dish):
                continue
            args: dict[str, Any] = {"dish_id": dish.dish_id, "quantity": dish.quantity}
            if replace_cart and i == 0:
                args["replace_cart"] = True
            result = await self._step(f"{call_id}-{i}", ADD, args, of=call_id)
            if result.get("ok") is not True:
                return {**result, "not_added": [d.dish_id for d in dishes[i:]]}
        preview = await self._step(f"{call_id}-{len(dishes)}", PREVIEW, {}, of=call_id)
        if preview.get("ok") is True:
            note = " ".join(note.split())[:MAX_NOTE]
            # Nothing is ordered yet, so a note that says it is would be untrue.
            self.progress.note = "" if says_ordered(note) else note
        return for_model(PREVIEW, preview)

    async def _is_there(self, call_id: str, i: int, draft: DraftDish) -> bool:
        """A dish that was in the cart before, and that the user did not ask for more of: the
        draft lists it because the order has it, so it is not added on top. Its quantity
        becomes the draft's."""
        held = self.held
        if (now := held.in_cart.get(draft.dish_id)) is None or held.dish is None:
            return False
        dish = await held.dish(draft.dish_id)
        if (
            dish is None
            or held.adds_more(dish.name)
            or dish_conflict(held.brief, dish, in_cart=True)
        ):
            return False
        if draft.quantity == now or draft.quantity < 1:
            return True
        args = {"dish_id": draft.dish_id, "quantity": draft.quantity}
        changed = await self._step(f"{call_id}-{i}", "update_cart_item", args, of=call_id)
        return changed.get("ok") is True


async def _draft_order(
    dishes: Annotated[
        list[DraftDish],
        Field(min_length=1, max_length=MAX_DRAFT_DISHES, description="The dishes to add."),
    ],
    replace_cart: Annotated[
        bool,
        Field(
            description="Empty a cart that holds another restaurant's dishes first. Only after "
            "the user agreed to lose that cart. Default false."
        ),
    ] = False,
    note: Annotated[
        str,
        Field(
            description="One short sentence for the user, in their language, on what you chose "
            "for them or had to replace, and why. No price or total: the app adds that. Empty if "
            "they got exactly what they named."
        ),
    ] = "",
) -> dict[str, Any]:
    """Add dishes to the cart and show the user the preview to confirm, in one step. Use it for
    every new order once you know the dish ids. What is in the cart already stays there: do not
    list it again, and take out what should go with update_cart_item (quantity 0) first. If a
    dish is refused, nothing after it is added and no preview is shown: read why, then go on."""
    raise NotImplementedError  # `GenieTools` runs it


def genie_tools(
    server: AbstractToolset[Any], *, call: Call, held: Held, trace: Trace
) -> GenieTools:
    drafts: FunctionToolset[Any] = FunctionToolset(id="genie")
    drafts.add_function(_draft_order, name=DRAFT_ORDER, takes_ctx=False)
    return GenieTools(CombinedToolset([server, drafts]), call=call, held=held, trace=trace)


# --- the last line of a turn that shows a preview -----------------------------------------------


_CLOSING = {
    "hinglish": ("Total ₹{total} hai. Order kar doon?", "Isme lagbhag {eta} minute lagenge."),
    "hindi": ("कुल ₹{total} है। ऑर्डर कर दूँ?", "इसमें लगभग {eta} मिनट लगेंगे।"),
    "english": (
        "That comes to ₹{total}. Shall I place the order?",
        "It should take about {eta} minutes, longer than you asked for.",
    ),
}


def missed_note(missed: Sequence[str], message: str, language: str | None) -> str:
    """ "2 of it and a gulab jamun", and there is no gulab jamun there: say so, or it looks like
    it was forgotten. Only of what the message names, in its words."""
    said = f" {' '.join(re.findall(r'[a-z]+', message.lower()))} "
    names = [name for name in dict.fromkeys(missed) if f" {name} " in said]
    if not names:
        return ""
    if language == "hinglish":
        return f"{names[-1].capitalize()} yahan nahi mila."
    return f"I couldn't find {names[-1]} there."


def closing_line(
    preview: Envelope, notes: Sequence[str], brief: Brief, language: str | None
) -> str:
    """What goes under the card: what the user should know first, a late delivery, the total."""
    order = preview["order_preview"]
    total, late = _CLOSING[language or "english"]
    eta = order.get("eta_minutes")
    said = [n if n[-1] in ".!?।" else f"{n}." for n in notes if n]
    if brief.max_eta is not None and isinstance(eta, int) and eta > brief.max_eta:
        said.append(late.format(eta=eta))
    said.append(total.format(total=f"{order['bill']['total']:,}"))
    return " ".join(said)


_STATUS = {
    "PLACED": (
        "is placed, and {place} has yet to accept it",
        "place ho gaya hai, {place} ne abhi accept nahi kiya",
    ),
    "ACCEPTED": ("has been accepted by {place}", "{place} ne accept kar liya hai"),
    "PREPARING": ("is being prepared at {place}", "{place} mein ban raha hai"),
    "OUT_FOR_DELIVERY": ("from {place} is on its way", "{place} se nikal chuka hai"),
    "DELIVERED": ("from {place} has been delivered", "{place} se deliver ho chuka hai"),
    "CANCELLED": ("from {place} was cancelled", "cancel ho chuka hai"),
}


def status_line(order: Envelope, now: datetime, language: str | None) -> str | None:
    """Where an order has got to, as the server has it. A model reads the steps still to come
    as if they had happened."""
    words = _STATUS.get(str(order.get("status")))
    if words is None:
        return None
    place = (order.get("restaurant") or {}).get("name") or "the restaurant"
    hinglish = language == "hinglish"
    said = words[hinglish].format(place=place)
    said = f"Aapka order {said}." if hinglish else f"Your order {said}."
    if order["status"] in {"DELIVERED", "CANCELLED"}:
        return said
    try:
        due = datetime.fromisoformat(str(order.get("estimated_delivery_at")))
        left = max(1, round((due - now).total_seconds() / 60))
    except (TypeError, ValueError):
        return said
    if hinglish:
        return f"{said} Lagbhag {left} minute aur."
    return f"{said} About {left} minute{'' if left == 1 else 's'} to go."


def _said(messages: Sequence[ModelMessage]) -> str:
    """The model's words in this turn: after the user's last message."""
    words: list[str] = []
    for message in messages:
        if isinstance(message, ModelResponse):
            words += [part.content for part in message.parts if isinstance(part, TextPart)]
        elif any(isinstance(part, UserPromptPart) for part in message.parts):
            words.clear()
    return " ".join(words).strip()


@dataclass
class _Written(StreamedResponse):
    """A reply written by code, in the shape of a model's. It used no tokens."""

    text: str = field(kw_only=True)
    at: datetime = field(default_factory=lambda: datetime.now(UTC), kw_only=True)

    async def _get_event_iterator(self) -> AsyncIterator[ModelResponseStreamEvent]:
        for event in self._parts_manager.handle_text_delta(
            vendor_part_id="text", content=self.text
        ):
            yield event

    async def close_stream(self) -> None:
        pass

    @property
    def model_name(self) -> str:
        return "twiggy"

    @property
    def provider_name(self) -> str | None:
        return None

    @property
    def provider_url(self) -> str | None:
        return None

    @property
    def timestamp(self) -> datetime:
        return self.at


class Closing(WrapperModel):
    """The model, except that once `line` has something to say, it says that instead. `line` is
    given what the model has said in this turn."""

    def __init__(self, wrapped: Model, line: Callable[[str], str | None]) -> None:
        super().__init__(wrapped)
        self._line = line
        self.wrote = 0  # replies written here: requests no model was sent

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[Any] | None = None,
    ) -> AsyncIterator[StreamedResponse]:
        said = _said(messages)
        line = self._line(said)
        if line is not None:
            self.wrote += 1
            line = f" {line}" if said else line
            yield _Written(model_request_parameters=model_request_parameters, text=line)
            return
        async with super().request_stream(
            messages, model_settings, model_request_parameters, run_context
        ) as stream:
            yield stream
