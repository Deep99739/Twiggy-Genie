"""Whether a message asks for a dish, or leaves Genie to guess one.

Nothing goes into the user's cart that they did not ask for. "One masala dosa" asks for it.
"Kuch chatpata khane ka man hai", "a dessert under 150" and "biryani" do not say which, so
Genie names a few and asks; it adds one when they pick it, say yes, or leave it to Genie.

What names a dish is read from the menu: words that fit one or two of its dishes ("dosa",
"fried rice") name one, and words that fit many ("paneer", "biryani") do not. `may_add` is a
rule in code, and the model of a turn that may not add has no tool to add with.
"""

import re
from collections.abc import Collection, Iterable

from twiggy.core.catalog import Request, dishes_called
from twiggy.core.query_diet import MENU_WORDS
from twiggy.genie.brief import FOR_OTHER
from twiggy.genie.confirm import classify_reply
from twiggy.genie.intent import Intent

A_FEW = 2  # words that fit more kinds of dish than this leave a choice

# "You choose", "surprise me", "whatever they recommend".
_LEFT_TO_GENIE = re.compile(
    r"\bsurprise\s+(?:me|us)\b|\byou\s+(?:choose|pick|decide|select)\b|\b(?:your|ur)\s+(?:choice|pick|call)\b"
    r"|\bup\s+to\s+you\b|\b(?:choose|pick|decide)\s+(?:one\s+)?(?:for\s+(?:me|us)|yourself)\b"
    r"|\bwhatever\s+(?:you|they|the\s+chef|is\s+good|looks\s+good)\b"
    r"|\b(?:tum|aap|tu|tumhi)\s+(?:hi\s+)?(?:choose|decide|pick|dekh)\b|\bapni\s+pasand\s+(?:se|ka|ki)\b",
    re.IGNORECASE,
)
# "My usual", "same as last time": an order they have made before.
_AGAIN = re.compile(
    r"\busual\b|\blast\s+(?:time|order)\b|\bre-?\s?order\b|\brepeat\b|\bsame\s+(?:as|order|again)\b"
    r"|\border\s+again\b|\bphir\s+se\b|\bpichh?l[aie]\b",
    re.IGNORECASE,
)
# An answer to dishes that were just shown: "yes, go ahead", "the first one", "that works".
_TAKES_IT = re.compile(
    r"^\s*(?:yes|yeah|yep|yup|ok|okay|sure|haan|han|ji|theek|thik|done|perfect|great)\b"
    r"|\bgo\s+ahead\b|\border\s+(?:it|that|this|one|them)\b|\b(?:add|get|take|send)\s+(?:me\s+)?(?:it|that|this|them)\b"
    r"|\b(?:the\s+)?(?:first|second|third|last|1st|2nd|3rd|cheapest|cheaper|other)\s+(?:one|wala|wali)\b"
    r"|\b(?:pehla|pehli|doosra|dusra|dusri|teesra|wahi|yehi|yahi)\b|\bthat\s+(?:one|works|sounds)\b"
    r"|\b(?:kar|mangwa|bhej|order\s+kar)\s*do\b",
    re.IGNORECASE,
)
_NOT_THAT = re.compile(
    r"\b(?:but|no|not|nahi|other\s+options?|something\s+else|else|more\s+options?|aur\s+(?:kya|batao|dikhao)|dont|mat|wait|later)\b|n['\u2019]t\b",
    re.IGNORECASE,
)

SUGGEST = (
    "This message does not say which dish, so nothing goes in the cart yet, and you have no tool "
    "to add one. Find what fits, then name two or three of those dishes, each with its restaurant "
    "and price, and ask which one they would like. The app shows them as cards with an Add button. "
    "Never say that you added, chose or will order something."
)


_CLOSES_GROUP = re.compile(
    r"\b(?:lock|close|finish|finali[sz]e|end|wrap\s+up)\b[^.?!]{0,20}\b(?:it|group|order|cart|this|up)\b"
    r"|\beveryone(?:['\u2019]?s|\s+is|\s+has)?\s+(?:in|done|added|ready|chosen|picked)\b"
    r"|\bwe(?:['\u2019]?re|\s+are)\s+(?:all\s+)?(?:done|ready|set)\b|\b(?:band|khatam)\s+kar",
    re.IGNORECASE,
)
_REFUSES = re.compile(
    r"\b(?:do\s+not|dont|not|never|no|wait|hold\s+on|later|nahi|nahin|nhi|mat|ruko|abhi\s+nahi)\b"
    r"|n['\u2019]t\b",
    re.IGNORECASE,
)
_CAN_YOU = re.compile(r"\b(?:can|could|will|would)\s+(?:you|we)\b|\bplease\b", re.IGNORECASE)


def may_lock(message: str, *, asked: bool) -> bool:
    """Whether the user said to close the group order, or agreed to it when asked. Not "don't
    lock it yet", nor "is everyone done?"."""
    if _REFUSES.search(message) or ("?" in message and not _CAN_YOU.search(message)):
        return False
    agrees = asked and (classify_reply(message) == "yes" or _TAKES_IT.search(message) is not None)
    return agrees or _CLOSES_GROUP.search(message) is not None


CHOOSE = (
    "The user has answered: they want you to go on, so do not ask which dish again. If they did "
    "not say which, take the dish your last message proposed (the first, if it named several), "
    "never one from an earlier message. Draft the order with it, and say in the note that you "
    "chose it."
)


def leaves_the_pick(message: str, *, offered: bool, asked: bool) -> bool:
    """ "Go ahead and order it", "you choose": a yes to going on that may not say to which."""
    if _REFUSES.search(message) or _NOT_THAT.search(message):
        return False
    if _LEFT_TO_GENIE.search(message):
        return True
    return (offered or asked) and _TAKES_IT.search(message) is not None


_ONE_MORE = re.compile(
    r"\b(?:more|another|extra)\b|\b(?:ek|do|teen|\d+)\s+aur\b|\baur\s+(?:ek|do|teen|\d+)\b",
    re.IGNORECASE,
)
_ADDS = re.compile(r"\b(?:add|daa?l|jod)\w*\b", re.IGNORECASE)


# "Roll me pyaaz mat dalwana", "no onions please", "extra cheese": the app cannot ask for that.
_TO_THE_KITCHEN = re.compile(
    r"\b(?:pyaa?z|onions?|lehsun|lahsun|garlic|namak|salt|mirchi?|chutney|sauce|cheese|butter|ghee|oil)\b"
    r"[^.?!]*\b(?:mat|mt|nahi|nhi|kam|zyada|jyada|extra|dal\w*|side)\b"
    r"|\b(?:no|without|less|extra|more|skip|hold\s+the)\s+(?:the\s+)?(?:onions?|garlic|salt|oil|sauce|cheese"
    r"|butter|ghee|chutney|pyaa?z)\b|\bcutlery\b|\bnote\b|\b(?:tell|ask)\s+the\s+(?:restaurant|chef)\b",
    re.IGNORECASE,
)
NO_NOTES = (
    "This app cannot pass a request on to the kitchen (no onion, extra spicy). If they ask for "
    "that, say so in one short clause; never promise it."
)
# Nothing on any menu here is a drink, and a model that finds none in one place says that
# another has them.
_DRINK = re.compile(
    r"\b(?:drinks?|beverages?|coke|cola|pepsi|sprite|soda|juice|lassi|chaas|buttermilk|shakes?"
    r"|milkshakes?|coffee|chai|tea|water|paani|beer|pee?ne\s+(?:ko|ke|ka|ki)|pine\s+(?:ko|ke|ka|ki))\b",
    re.IGNORECASE,
)
NO_DRINKS = (
    "No restaurant on Twiggy sells drinks. If they ask for one, say so, and never say or guess "
    "that some other place has them."
)
THEIR_DISH = (
    "What they ask for someone else (veg, mild) is about that person's dish only. The rest of "
    "the cart stays as it is."
)


def reminders(message: str) -> str | None:
    """Rules that few messages need, for the turns that do."""
    said = [
        NO_NOTES if _TO_THE_KITCHEN.search(message) else None,
        NO_DRINKS if _DRINK.search(message) else None,
        THEIR_DISH if FOR_OTHER.search(message) else None,
    ]
    return " ".join(filter(None, said)) or None


def adds_more(message: str, dish: str) -> bool:
    """Whether the message wants more of a dish that is in the cart already: "one more", or
    "add" with its name. "Yes, order it all" does not."""
    if _ONE_MORE.search(message):
        return True
    said = set(re.findall(r"\w+", message.lower()))
    name = re.sub(r"\(.*?\)", " ", dish).lower().split()
    return _ADDS.search(message) is not None and bool(said & set(name))


def names_a_dish(request: Request, names: Collection[str]) -> bool:
    """Whether the food words fit one or two kinds of dish on the menu. Of several dishes
    named together, one is enough."""
    return any(
        1 <= len(dishes_called(words, names)) <= A_FEW for words in (request.words, *request.groups)
    )


def may_add(
    message: str,
    intent: Intent,
    request: Request,
    *,
    names: Collection[str],
    wanted: Iterable[str] = (),
    offered: bool = False,
    asked: bool = False,
) -> bool:
    """Whether this message lets Genie put a dish in the cart.

    `names`: every dish on the menu. `wanted`: the food words asked for earlier in this chat,
    if they still stand. `offered`: dishes were shown lately. `asked`: Genie's last words were a
    question."""
    if intent.kind in {"edit_cart", "reorder", "checkout"}:
        return True
    left = _LEFT_TO_GENIE.search(message) or _AGAIN.search(message)
    if left and _REFUSES.search(message[: left.start()]) is None:
        return True
    if (offered or asked) and _NOT_THAT.search(message) is None:
        picked = _TAKES_IT.search(message) is not None or classify_reply(message) == "yes"
        if picked or (offered and intent.refers_to_previous):
            return True
    if intent.kind == "question" and "?" in message:
        return False  # "is the pav bhaji spicy?"
    if names_a_dish(request, names):
        return True
    # "Try again", "anywhere is fine": the dish was named before, and nothing new is asked for.
    new_food = any({w, w + "s", w.removesuffix("s")} & MENU_WORDS for w in request.words)
    return not new_food and 1 <= len(dishes_called(wanted, names)) <= A_FEW
