"""What the user has asked for so far in a chat: one typed brief that every step is held to.

"A dessert under 150, only from Dosa Junction 7", then "you choose": a model that reads the
second message on its own picks something for ₹399 from somewhere else. So each message is
merged into a saved brief (`merge`), and code applies it: the first search of a turn carries
it (`filled_search`), a dish that breaks it is not added (`dish_conflict`), and the preview is
held to its price limit. The model is told what stands (`note`) but cannot change it.

Who decides what:

- The words are read by the same reader that search uses (`read_request`), so the brief and
  a search never disagree about "300 ke andar".
- The intent model only fills in what that reader cannot see (a dish's name, "four hundred"),
  and proposes what a message takes back (`Intent.drops`). A dish it names must be in the
  message, and an allergen is never dropped on its word: only "nuts are fine" does that.
- A new dish keeps the limits and forgets what was about the old dish (its quantity, how
  spicy, vegetarian) and the restaurant, unless the user said only that one would do. A dish
  named in answer to a question ("masala or plain?") is still the same request.
- "Only from there" ends when the user says so: another place, anywhere, or a plain yes to one
  Genie named or asked about. "You choose" is not that, nor "go ahead" after "they are closed",
  and the intent model's word for it is not enough.
  It holds for a place this service does not have, too.
- An order ends the brief: the next request starts afresh (the caller does this).

The saved profile is not in here. The server enforces it whatever was said.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from twiggy.core.catalog import read_request
from twiggy.core.policy import allergen_tags
from twiggy.core.query_limits import CHOOSE_FOR_ME
from twiggy.db.models import Dish, Restaurant
from twiggy.genie.confirm import classify_reply, only_approves
from twiggy.genie.intent import Intent

ABOUT_FOOD = frozenset({"order", "edit_cart", "checkout", "reorder", "question"})

_ONLY = re.compile(
    # "from X only", but not "from X, only one" or "from X, sirf 300 rupaye"
    r"\bonly\s+(?:from|at|there)\b|\b(?:from|at)\s[^.,;!?]{2,60}?\bonly\b(?=\s*(?:$|[.,;!?]))"
    r"|\bnowhere\s+else\b|\bsirf\b[^.,;!?]*\bse\b|\bse\s+hi\b"
    # "not from any other restaurant", "don't use another place"
    r"|(?:\b(?:no|not|never|cannot|without)|n['\u2019]t)\b(?:\s+\w+){0,3}?\s+"
    r"(?:(?:any|another|other|different|some)\s+){1,2}(?:place|restaurant)s?\b"
    r"|\bno\s+other\s+(?:place|restaurant)\b"
    r"|(?:\bnot|\bnever|n['\u2019]t)\b(?:\s+\w+){0,2}?\s+(?:any\s*where|elsewhere)\b",
    re.IGNORECASE,
)
_EACH = re.compile(
    r"\b(?:each|apiece|per\s+(?:dish|person|head|plate|piece|item))\b", re.IGNORECASE
)
_ANY_PRICE = re.compile(
    r"\b(?:price|budget|cost|money)\s+(?:(?:really|just)\s+)?(?:does\s*n['\u2019]?o?t\s+(?:really\s+)?"
    r"matter|does\s+not\s+matter|(?:is\s+)?(?:no|not\s+an?)\s+(?:issue|bar|problem))"
    r"|\bforget\s+(?:about\s+)?(?:the|my)\s+(?:price|budget|limit)\b"
    r"|\bany\s+(?:price|budget)\b(?=\s*(?:$|[.,;!?]|is\b|will\b|works\b|fine\b|ok\b))|\bno\s+(?:price|budget)?\s*limit\b",
    re.IGNORECASE,
)
_ANYWHERE = re.compile(
    r"\bany\s*where\b(?!\s+(?:but|except|else\s+but))|\bsome\s*where\s+else\b"
    r"|\b(?:any|another|some|(?:some|any)\s+other)\s+(?:place|restaurant)\b"
    r"|\bkah[ia]+n?\s+(?:se\s+)?(?:bhi|aur)\b|\b(?:kisi|koi)\s+(?:bhi|aur|dusr[ei])\s+(?:jagah|restaurant)\b",
    re.IGNORECASE,
)
# A message of these words alone takes nothing back, whatever the intent model makes of it.
_GO_AHEAD = re.compile(
    r"(?:\W|\b(?:go|ahead|and|order|it|that|this|them|one|yes|yeah|ok|okay|sure|haan|please|just|now"
    r"|do|place|confirm|proceed|kar|karo|de|dedo|you|choose|pick|decide|anything|whatever|fits?|my"
    r"|profile|the|for|me)\b)*+",
    re.IGNORECASE,
)
_ELSEWHERE = re.compile(r"\b(?:elsewhere|other\s+(?:places|restaurants))\b", re.IGNORECASE)
# What Genie says when the restaurant asked for will not do.
_UNAVAILABLE = re.compile(
    r"\b(?:closed|unavailable|not\s+(?:open|available|found)|no\s+(?:such|restaurant)|instead"
    r"|(?:could|can|does|is|do|are)(?:n['\u2019]t|\s*not))\b",
    re.IGNORECASE,
)
_NOT_VEG = re.compile(
    r"\b(?:chicken|chiken|mutton|fish|prawns?|crab|lamb|keema|eggs?|anda|murgh?)\b", re.IGNORECASE
)
_SOMEONE = (
    r"(?:mumm?y|mom|mum|maa|mother|papa|dad|daddy|father|bhai|bhaiya|behe?n|didi|sister|brother"
    r"|wife|husband|biwi|pati|gf|bf|girlfriend|boyfriend|partner|friends?|dost|beta|beti|son"
    r"|daughter|kids?|child|children|bacch?[aeo]\w*|baby|roommate|flatmate|colleague|boss|uncle"
    r"|aunty?|dad[ai]|nan[ai]|grand\w+|guest|mehmaan|him|her|uske|unke)"
)
# "Mummy ke liye", "for my son": what follows is about their dish.
FOR_OTHER = re.compile(
    rf"\b{_SOMEONE}\s+(?:k[ei]?\s+)?liye\b|\bfor\s+(?:(?:my|our|the)\s+)?{_SOMEONE}\b",
    re.IGNORECASE,
)
_SWAP = re.compile(
    r"\b(?:replac\w*|instead|swap\w*|switch\w*|change|rather|badal\w*|ki\s+jagah)\b", re.IGNORECASE
)
_DIET_OF_PERSON = re.compile(
    r"\b(?:i|we|he|she|they|everyone|all\s+of\s+us|my\s+\w+)(?:['\u2019]?(?:m|re|s))?\s+"
    r"(?:(?:am|are|is|eats?|only|a|an|strictly|pure|strict|have|follow|all|both)\s+){0,4}"
    r"(?:pure\s+)?(?:veg|vegetarians?|vegans?|jains?)\b(?!\s+\w*(?:biryani|dosa|thali|dish|food\s+from))"
    r"|\bmain\s+(?:veg|vegetarian|shakahari|jain)\b",
    re.IGNORECASE,
)
_IN_ALL = re.compile(r"\b(?:in\s+all|total|altogether|comes?\s+to|for\s+(?:all|both))\b", re.I)
_YES = re.compile(r"\s*(?:yes|yeah|yep|yup|sure|haan)\b", re.IGNORECASE)
# "Acha chal, wo wala de de" gives in to what was offered.
_GIVES_IN = re.compile(
    r"\s*(?:ac+h+a|ok|okay|chalo?|chl|theek|thik|fine)\b.*\b(?:de\s?d[eo]|dedo|wahi|wohi|le\s?lo|mangwa\w*"
    r"|kar\s?d[eo]|krd[eo]|that\s+(?:one|works)|go\s+ahead)\b",
    re.IGNORECASE,
)
_BUT = re.compile(r"\b(?:but|no|not|other|another|else|different)\b", re.IGNORECASE)
# "from Moonlight Tiffin Room": a name, for when the intent model did not read the message.
_FROM_NAME = re.compile(
    r"\b(?:from|at|From|At)\s+([A-Z][\w'\u2019&]*(?:\s+[A-Z0-9][\w'\u2019&]*)*)"
)
# "Ok, eggs and peanuts are fine now": the whole sentence, with nothing else in it.
_SENTENCES = re.compile(r"(?<=[.!?;\n])")
_FINE = re.compile(
    r"(?:(?:ok|okay|actually|yes|sorry|well|but|and|now|some)\b[ ,]*+)*+(?P<names>[a-z][a-z ,&]*?)"
    r"\s+(?:(?:is|are)\s+(?:totally\s+|perfectly\s+|also\s+)?(?:fine|ok|okay|alright|allowed)"
    r"(?:\s+(?:now|too|today|with\s+me|by\s+me|for\s+me))?|chaleg[ai])\s*[.!;]*",
    re.IGNORECASE,
)
MAX_ALLOWING = 100  # characters: a longer sentence says something else as well
_AND = re.compile(r"\s*(?:,|&|\band\b)\s*", re.IGNORECASE)
_RUPEES = re.compile(r"(?:₹|\bRs\.?)\s*(\d[\d,]*)", re.IGNORECASE)
_WORDS = re.compile(r"\w+")


class Place(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str = ""  # empty: no restaurant here has this name
    name: str


class Brief(BaseModel):
    model_config = ConfigDict(frozen=True)

    dish: str | None = None  # in the user's words
    quantity: int | None = None
    restaurant: Place | None = None
    only: bool = False  # no other restaurant will do
    not_from: tuple[Place, ...] = ()
    max_price: int | None = None
    each: bool = False  # the limit is for each dish, not for the order
    min_total: int | None = None  # "at least 3,000 rupees of food"
    max_eta: int | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    veg: bool = False
    jain: bool = False
    diet_of_person: bool = False  # "I'm vegetarian", not "a veg dosa": it outlives the dish
    diet_for_other: bool = False  # "something veg for mum": her dish only
    avoid: tuple[str, ...] = ()  # allergens to leave out of this order; not in the profile

    def stored(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_defaults=True)

    @classmethod
    def from_stored(cls, data: Any) -> "Brief":
        try:
            return cls.model_validate(data or {})
        except ValidationError:
            return cls()


# --- merging a message ------------------------------------------------------------------------


def merge(
    brief: Brief, text: str, intent: Intent, restaurants: Sequence[Restaurant], *, asked: str = ""
) -> Brief:
    """`brief` after the user's message `text`. `asked` is what Genie said right before it, if
    that was a question or an offer."""
    read = read_request(text, restaurants)
    if intent.kind not in ABOUT_FOOD:
        # Whatever else the message is about, what must not be eaten is remembered.
        avoid = tuple(sorted({*brief.avoid, *read.diet.exclude}))
        return brief if avoid == brief.avoid else brief.model_copy(update={"avoid": avoid})
    words = set(_WORDS.findall(text.lower()))
    dish = _named_in(text, intent.dish) if intent.has_target else None
    agreed = bool(asked) and _YES.match(text) is not None and _BUT.search(text) is None
    agreed = agreed or (
        bool(asked)
        and (
            classify_reply(text) == "yes"
            or only_approves(text)
            or (_GIVES_IN.match(text) is not None and _BUT.search(text) is None)
        )
    )
    dropped = () if _GO_AHEAD.fullmatch(text) else intent.drops
    new: dict[str, Any] = {}

    if intent.kind == "reorder" or (dish and intent.kind == "order"):
        new.update(dish=dish, min_spice=None, max_spice=None, **_diet_after(brief))
        if not asked:
            new["quantity"] = None
            if not brief.only:
                new["restaurant"] = None
    elif intent.kind == "edit_cart" and dish and dish != brief.dish and _SWAP.search(text):
        # "Replace it with butter chicken": what was said of the first dish was not of this one.
        # "Add a coke" replaces nothing, so there it all stands.
        new.update(dish=dish, min_spice=None, max_spice=None, **_diet_after(brief))
    elif brief.diet_for_other and dish and _NOT_VEG.search(dish) and not read.diet.veg_only:
        # "Add a chicken roll", after something veg for mum: this one is not hers.
        new.update(_diet_after(brief))
    if intent.quantity is not None and intent.quantity > 0:
        new["quantity"] = intent.quantity

    # Where from.
    named = _place(read.named) if read.named is not None else None
    only = _ONLY.search(text) is not None
    if named is None and only:
        named = _unknown_place(text, intent.restaurant)
    if brief.only and named is not None and not only and intent.kind == "question":
        named = None  # "is Chaat Hub 1 open?" asks about it, and orders nothing there
    offered = _offers_another(asked, brief, restaurants)
    if named is not None:
        new.update(restaurant=named, only=only)
    elif only and brief.restaurant is not None:
        new.update(restaurant=brief.restaurant, only=True)
    elif (
        (_ANYWHERE.search(text) and not only)
        or ("restaurant" in dropped and not brief.only)
        or (offered and agreed)
        or (offered and not brief.only and words & CHOOSE_FOR_ME)
    ):
        new.update(restaurant=None, only=False)
    refused = {p.id: p for p in (*brief.not_from, *map(_place, read.left_out))}
    if named is not None:
        refused.pop(named.id, None)
    new["not_from"] = tuple(refused.values())

    # How much, how soon, how hot.
    floor = read.limits.min_total
    price = read.limits.max_price if read.limits.max_price is not None else intent.max_total
    if floor is not None:  # the intent model may take it for a limit
        new["min_total"] = floor
        price = None if price == floor else price
        if price is None and (brief.max_price or floor) < floor:
            new.update(max_price=None, each=False)
    if price is not None:
        new.update(max_price=price, each=_EACH.search(text) is not None)
        if floor is None and price < (brief.min_total or 0):
            new["min_total"] = None
    elif _ANY_PRICE.search(text) or "price" in dropped:
        new.update(max_price=None, each=False, min_total=None)
    elif agreed and brief.max_price is not None:
        new["max_price"] = _raised_to(brief, asked)
    eta = read.limits.max_eta if read.limits.max_eta is not None else intent.max_eta_minutes
    if eta is not None:
        new["max_eta"] = eta
    elif "time" in dropped:
        new["max_eta"] = None
    if read.spice.minimum is not None or read.spice.maximum is not None:
        new.update(min_spice=read.spice.minimum, max_spice=read.spice.maximum)
    elif "spice" in dropped:
        new.update(min_spice=None, max_spice=None)

    # What must not be in it.
    if read.diet.veg_only:
        new["veg"] = True
    if read.diet.jain_only:
        new["jain"] = True
    if (read.diet.veg_only or read.diet.jain_only) and _DIET_OF_PERSON.search(text):
        new["diet_of_person"] = True
    if read.diet.veg_only or read.diet.jain_only:
        new["diet_for_other"] = FOR_OTHER.search(text) is not None
    allowed = _allowed_again(text) if brief.avoid else set[str]()
    new["avoid"] = tuple(sorted((set(brief.avoid) - allowed) | set(read.diet.exclude)))
    return brief.model_copy(update=new)


def after_clearing(brief: Brief) -> Brief:
    """What is left of the brief once the user had the cart emptied: a new start, except for what
    must not be eaten."""
    kept = {"avoid": brief.avoid, "diet_of_person": brief.diet_of_person, **_diet_after(brief)}
    return Brief().model_copy(update=kept)


def _diet_after(brief: Brief) -> dict[str, bool]:
    """Which diet words outlive the dish they came with."""
    kept = brief.diet_of_person
    return {"veg": brief.veg and kept, "jain": brief.jain and kept}


def _allowed_again(text: str) -> set[str]:
    """Allergens the user says are fine after all. Only that, in so many words, ends "no nuts".
    Anything else in the sentence, and it is not that: "nuts are fine, right?", "free of nuts
    is fine", "for my brother, nuts are fine". Nor does one kind allow all of them: after "no
    nuts", "cashews are fine" would let almonds in, since dishes only say "tree nut"."""
    allowed: set[str] = set()
    for sentence in _SENTENCES.split(text):
        said = " ".join(sentence.split())
        if len(said) > MAX_ALLOWING or (fine := _FINE.fullmatch(said)) is None:
            continue
        names = [n.lower() for n in _AND.split(fine["names"]) if n]
        tags = [allergen_tags(n) for n in names]
        whole = [
            n.removesuffix("s") in {"nut", *(t.replace("_", " ") for t in found or ())}
            for n, found in zip(names, tags, strict=True)
        ]
        if all(whole):
            allowed.update(tag for found in tags for tag in found or ())
    return allowed


def _unknown_place(text: str, name: str | None) -> Place | None:
    """A restaurant the user named that is not one of ours."""
    if name and _named_in(text, name):
        return Place(name=" ".join(name.split()))
    found = _FROM_NAME.search(text)
    return Place(name=found[1]) if found else None


def _offers_another(asked: str, brief: Brief, restaurants: Sequence[Restaurant]) -> bool:
    """Whether Genie's question was about ordering from another restaurant than the one asked
    for. If only that one will do, saying that it is closed is not an offer of another."""
    if not asked or brief.restaurant is None:
        return False
    found = read_request(asked, restaurants)
    named = [r for r in (found.named, *found.not_searched) if r is not None]
    if any(r.id != brief.restaurant.id for r in named):
        return True
    if brief.only:
        return any(
            _ANYWHERE.search(q)
            or _ELSEWHERE.search(q)
            or any(name != brief.restaurant.name for name in _FROM_NAME.findall(q))
            for q in re.findall(r"[^.!?\n]*\?", asked)
        )
    return _UNAVAILABLE.search(asked) is not None


def _place(restaurant: Restaurant) -> Place:
    return Place(id=restaurant.id, name=restaurant.name)


def _named_in(text: str, dish: str | None) -> str | None:
    """`dish` if the message really has those words."""
    words = _WORDS.findall((dish or "").lower())
    return " ".join(words) if words and set(words) <= set(_WORDS.findall(text.lower())) else None


def _raised_to(brief: Brief, asked: str) -> int:
    """The limit after a yes to `asked`: the price the question was about. That is the one in
    the question; else the lowest above the limit, never a dearer one named in passing."""
    limit = brief.max_price or 0
    question = re.findall(r"[^.!?\n]*\?", asked)
    in_question = _prices(question[-1]) if question else []
    above = [n for n in in_question or _prices(asked) if n > limit]
    if not above:
        return limit
    price = min(above)
    if brief.each or _IN_ALL.search(asked):
        return price
    return max(limit, price * (brief.quantity or 1))


def _prices(text: str) -> list[int]:
    return [int(found.replace(",", "")) for found in _RUPEES.findall(text)]


# --- applying it ------------------------------------------------------------------------------


def dish_conflict(brief: Brief, dish: Dish, *, in_cart: bool = False) -> str | None:
    """Why `dish` is not what the user asked for in this chat, for the model to act on.

    `in_cart`: they put it in the cart before. "Something veg for mum" is about her dish, not
    about the chicken roll that is already there. "I'm vegetarian" is about both."""
    theirs = in_cart and not brief.diet_of_person
    refused = next((p for p in brief.not_from if p.id == dish.restaurant_id), None)
    unwanted = sorted(set(brief.avoid) & set(dish.allergens))
    if brief.restaurant is not None and dish.restaurant_id != brief.restaurant.id:
        why = f"is not from {brief.restaurant.name}, where the user asked to order"
        why += " and nowhere else" if brief.only else ""
    elif refused is not None:
        why = f"is from {refused.name}, which the user asked to avoid"
    elif unwanted:
        why = f"contains {_spoken(unwanted)}, which the user asked to leave out of this order"
    elif brief.veg and not theirs and dish.veg_type != "veg":
        why = "is not vegetarian, which the user asked for"
    elif brief.jain and not theirs and not dish.jain_friendly:
        why = "is not Jain-friendly, which the user asked for"
    elif brief.each and brief.max_price is not None and dish.price > brief.max_price:
        why = f"is ₹{dish.price:,}, and the user said at most ₹{brief.max_price:,} each"
    else:
        return None
    return (
        f"{dish.name} {why}. Nothing was added. Find a dish that fits. If there is none, say so "
        "and ask whether another one is fine, naming one."
    )


def spared_by(text: str, groups: Sequence[Sequence[str]], dish: str) -> bool:
    """ "2 kung pao and 2 veg noodles": the veg is said of the noodles, so it does not keep the
    kung pao out. Only for a dish that the message names, beside one that it calls veg."""
    if len(groups) < 2:
        return False
    said = text.lower()
    called_veg = [g for g in groups if g and _veg_before(g[0]).search(said)]
    mine = [g for g in groups if set(g) & set(_WORDS.findall(dish.lower()))]
    return bool(mine and called_veg) and not any(g in called_veg for g in mine)


def _veg_before(word: str) -> re.Pattern[str]:
    return re.compile(rf"\b(?:veg|vegetarian|jain)\s+(?:\w+\s+)?{re.escape(word)}")


def cart_conflict(brief: Brief, cart: Mapping[str, Any]) -> str | None:
    """The same for what is already in a cart, by where it is from and what must not be in it.
    Not by "vegetarian": that was said of one dish, and another may be there on purpose. A
    group's dishes are each guest's own business."""
    place = cart.get("restaurant") or {}
    lines = [line for line in cart.get("lines") or [] if not line.get("for_group_member")]
    if not lines:
        return None
    wanted = brief.restaurant
    if wanted is not None and place.get("id") != wanted.id:
        return (
            f"The cart holds dishes from {place.get('name')}, and the user asked to order from "
            f"{wanted.name}. No preview was made. Say so, and ask what they would like to do."
        )
    if refused := next((p for p in brief.not_from if p.id == place.get("id")), None):
        return (
            f"The cart holds dishes from {refused.name}, which the user asked to avoid. No preview "
            "was made. Say so, and offer the same from another restaurant."
        )
    total = (cart.get("bill") or {}).get("total")
    if brief.min_total is not None and isinstance(total, int) and total < brief.min_total:
        return (
            f"The cart comes to ₹{total:,}, and the user asked for at least ₹{brief.min_total:,} "
            "of food. No preview was made. Add more of it, or other dishes from there."
        )
    for line in lines:
        if unwanted := sorted(set(brief.avoid) & set(line.get("allergens") or [])):
            return (
                f"{line.get('name')} is in the cart and contains {_spoken(unwanted)}, which the "
                "user asked to leave out. No preview was made. Take it out, or ask them."
            )
    return None


def filled_search(
    brief: Brief, args: Mapping[str, Any], restaurants: Sequence[Restaurant]
) -> dict[str, Any]:
    """A `search_restaurants` call's arguments, with what stands and the model left out."""
    out = dict(args)
    query = str(out.get("query") or "")
    read = read_request(query, restaurants)
    if brief.restaurant is not None and brief.restaurant.id and read.named is None:
        query = f"{query} from {brief.restaurant.name}"
    if missing := [tag for tag in brief.avoid if tag not in read.diet.exclude]:
        query = f"{query} without {' and '.join(tag.replace('_', ' ') for tag in missing)}"
    if query.strip():
        out["query"] = query.strip()
    if read.limits.max_price is None:
        _at_most(out, "max_price", brief.max_price)
    if read.limits.max_eta is None:
        _at_most(out, "max_eta_minutes", brief.max_eta)
    levels = ("min_spice_level", "max_spice_level")
    if read.spice.minimum is read.spice.maximum is None and all(out.get(n) is None for n in levels):
        given = zip(levels, (brief.min_spice, brief.max_spice), strict=True)
        out.update({name: level for name, level in given if level is not None})
    if brief.veg:
        out["veg_only"] = True
    return out


def held_preview(brief: Brief, args: Mapping[str, Any], *, budget: int | None) -> dict[str, Any]:
    """A `preview_order` call's arguments. The user's limit is always sent. One the user did not
    give is not, when it is only the profile's `budget`: the server checks that itself, and
    asks for a second yes. Nor is the least they want to spend."""
    out = dict(args)
    if brief.max_price is not None and not brief.each:
        _at_most(out, "max_total", brief.max_price)
    elif out.get("max_total") in (budget, brief.min_total):
        out.pop("max_total", None)
    return out


def _at_most(args: dict[str, Any], name: str, limit: int | None) -> None:
    given = args.get(name)
    if limit is not None:
        args[name] = min(given, limit) if isinstance(given, int) else limit


def _spoken(tags: Sequence[str]) -> str:
    return ", ".join(tag.replace("_", " ") for tag in tags)


def standing(brief: Brief) -> str:
    """What stands, in a few words; empty if nothing does."""
    parts: list[str] = []
    if brief.dish:
        count = f"{brief.quantity} × " if brief.quantity else ""
        parts.append(f"{count}“{brief.dish}”")
    if brief.restaurant is not None:
        parts.append(f"{'only ' if brief.only else ''}from {brief.restaurant.name}")
    if brief.not_from:
        parts.append(f"nothing from {', '.join(p.name for p in brief.not_from)}")
    if brief.max_price is not None:
        parts.append(f"at most ₹{brief.max_price:,} {'for each dish' if brief.each else 'in all'}")
    if brief.min_total is not None:
        parts.append(f"at least ₹{brief.min_total:,} of food")
    if brief.max_eta is not None:
        parts.append(f"delivered within {brief.max_eta} minutes")
    if brief.min_spice is not None or brief.max_spice is not None:
        parts.append(f"spice level {brief.min_spice or 1} to {brief.max_spice or 5}")
    if brief.veg or brief.jain:
        parts.append("Jain-friendly" if brief.jain else "vegetarian")
    if brief.avoid:
        parts.append(f"without {_spoken(brief.avoid)}")
    return "; ".join(parts)


def note(brief: Brief) -> str | None:
    """The same, for the model of a turn."""
    stands = standing(brief)
    if not stands:
        return None
    return (
        f"What the user has asked for in this chat, still standing: {stands}. The app "
        'holds every order to it, even after "you choose" or "anything". If nothing fits, add '
        "nothing: say so, name the closest dish with its price, and ask if they want it instead."
    )
