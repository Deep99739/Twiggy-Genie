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
from twiggy.core.lexicon import FILLER
from twiggy.core.query_diet import MENU_WORDS
from twiggy.genie.brief import FOR_OTHER
from twiggy.genie.confirm import classify_reply, only_approves
from twiggy.genie.intent import Intent

A_FEW = 2  # words that fit more kinds of dish than this leave a choice

# "You choose", "surprise me", "whatever they recommend".
_LEFT_TO_GENIE = re.compile(
    r"\bsurprise\s+(?:me|us)\b|\byou\s+(?:choose|pick|decide|select)\b|\b(?:your|ur)\s+(?:choice|pick|call)\b"
    r"|\bup\s+to\s+you\b|\b(?:choose|pick|decide)\s+(?:one\s+)?(?:for\s+(?:me|us)|yourself)\b"
    r"|\bwhatever\s+(?:you|they|the\s+chef|is\s+good|looks\s+good)\b"
    r"|\b(?:kuch|kuchh|koi)\s*(?:sa\s+|si\s+)?bhi\b|\bany\s+(?:one|of\s+(?:them|these|those))\b"
    r"|\banything\s+(?:is\s+fine|works|will\s+do|goes)\b"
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
    r"|\b(?:kar|mangwa|bhej|de|laga)\s*d[eo]\b|\bkrd[eo]\b|\bdedo\b",
    re.IGNORECASE,
)
_NOT_THAT = re.compile(
    r"\b(?:but|no|not|nah[iy]n?|nhi|meh[ae]?ng[aei]|other\s+options?|something\s+else|else|more\s+options?|aur\s+(?:kya|batao|dikhao)|dont|mat|wait|later)\b|n['\u2019]t\b",
    re.IGNORECASE,
)

# "Ok, some paneer thing for 200" starts like a yes and asks for something new.
_OPEN = re.compile(r"\b(?:kuchh?|koi|some(?:thing)?|any(?:thing)?)\b", re.IGNORECASE)
_THAT_ONE = re.compile(
    r"\bgo\s+ahead\b|\b(?:first|second|third|last|1st|2nd|3rd|cheapest)\s+(?:one|wala|wali)\b"
    r"|\b(?:pehla|pehli|doosra|dusra|dusri|teesra|wahi|yehi|yahi|wo|that)\b",
    re.IGNORECASE,
)
_SWAPS = re.compile(
    r"\b(?:swap|replace|switch|change|exchange)\b.*\b(?:for|with|to|by)\b|\binstead\b"
    r"|\bki\s+jagah\b|\bbadal\w*\b",
    re.IGNORECASE,
)
# What says that the cart may go: another restaurant's dish takes its place.
_REPLACES = re.compile(
    r"\b(?:replac\w*|instead|swap\w*|switch\w*|chang\w*|badal\w*|hata\w*|hta\w*|nikaa?l\w*|remov\w*"
    r"|clear\w*|empty|khaa?li|delet\w*|scrap|forget|ch+h?o[dr]\w*|rehne|cancel\w*|new\s+order"
    r"|start\s+(?:over|again|fresh)|ki\s+jagah)\b",
    re.IGNORECASE,
)
_NOT_BEFORE = re.compile(
    r"(?:\b(?:do\s+not|dont|never|mat|without|not)|n['\u2019]t)\s+(?:\w+\s+){0,2}$", re.IGNORECASE
)
_NOT_AFTER = re.compile(r"\s*(?:mat|nahi|nahin|nhi|na)\b", re.IGNORECASE)
_ASKS_TO_REPLACE = re.compile(
    r"\b(?:replac\w*|instead|swap\w*|remov\w*|clear\w*|hata\w*|badal\w*|khaa?li|ki\s+jagah)\b",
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


# "What would you like to eat?" leaves nothing to say yes to. "Which one?" does: the first.
_WHAT = re.compile(
    r"\bwhat(?:\s+else)?\s+(?:would|do|can|should|are|shall)\b|\banything\s+else\b|\bkuch\s+aur\b"
    r"|\bkya\s+(?:khan[ae]|khaoge|chahiye|mangwan[ae]|len[ae]|pasand|(?:order\s+)?karn[ae])\b",
    re.IGNORECASE,
)


def asks_what(question: str) -> bool:
    return _WHAT.search(question) is not None


def keeps_it(message: str) -> bool:
    """ "Don't remove the rolls", "cart mat hatana", "hatana mat": it says what must not go."""
    return any(
        _NOT_BEFORE.search(message[: m.start()]) or _NOT_AFTER.match(message[m.end() :])
        for m in _REPLACES.finditer(message)
    )


def asks_again(message: str) -> bool:
    """ "My usual", "same as last time"."""
    return _AGAIN.search(message) is not None


# "Nvm, remove it": the thing they were just offered, not what they chose before.
_NEVER_MIND = re.compile(
    r"\b(?:nvm|never\s?mind|forget\s+(?:it|that)|leave\s+(?:it|that)|rehne\s+d[eo]|jaane\s+do)\b",
    re.I,
)
_EVERYTHING = re.compile(r"\b(?:everything|all|cart|sab|sabh?i|pura|poora)\b", re.IGNORECASE)


def turns_down_an_offer(message: str, *, asked: str) -> bool:
    """Whether the message only waves away what Genie's last question was about."""
    return bool(asked) and (
        _NEVER_MIND.search(message) is not None and _EVERYTHING.search(message) is None
    )


def may_replace(message: str, *, asked: str) -> bool:
    """Whether the dishes in the cart may go for another restaurant's: the user said so, or said
    yes when Genie asked. `asked`: Genie's last words, if they were a question."""
    if turns_down_an_offer(message, asked=asked):
        return False
    if _REPLACES.search(message):
        return not keeps_it(message)
    # "Your cart has 2 paneer. Add gulab jamun from Biryani Express too?" does not say that the
    # paneer goes, so only what the question itself says counts.
    questions = " ".join(re.findall(r"[^.!?\n\u0964]*\?", asked))
    if not _ASKS_TO_REPLACE.search(questions) or _REFUSES.search(message):
        return False
    return _agrees(message) or _TAKES_IT.search(message) is not None


def may_lock(message: str, *, asked: bool) -> bool:
    """Whether the user said to close the group order, or agreed to it when asked. Not "don't
    lock it yet", nor "is everyone done?"."""
    if _REFUSES.search(message) or ("?" in message and not _CAN_YOU.search(message)):
        return False
    agrees = asked and (_agrees(message) or _TAKES_IT.search(message) is not None)
    return agrees or _CLOSES_GROUP.search(message) is not None


CHOOSE = (
    "The user has answered: they want you to go on, so do not ask which dish again. If they did "
    "not say which, take the dish your last message proposed (the first, if it named several), "
    "never one from an earlier message. Draft the order with it, and say in the note that you "
    "chose it."
)


def leaves_the_pick(message: str, *, offered: bool, asked: bool, asked_what: bool = False) -> bool:
    """ "Go ahead and order it", "you choose": a yes to going on that may not say to which."""
    if _REFUSES.search(message) or _NOT_THAT.search(message):
        return False
    if _LEFT_TO_GENIE.search(message):
        return True
    if asked_what and _agrees(message):
        return False
    takes = _TAKES_IT.search(message) is not None or only_approves(message)
    return (offered or asked) and takes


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
_BOT = re.compile(
    r"\b(?:bot|robot|a\.?i\.?|human|insaan|machine|chatgpt|gemini|real\s+person)\b", re.IGNORECASE
)
AN_AI = "If they ask what you are: you are an AI assistant. Say so plainly; never deny it."
_SUPPORT = re.compile(
    r"\b(?:refund\w*|complain\w*|shikaya\w*|manager|customer\s+care|support|helpline|compensat\w*"
    r"|pais[ae]\s+(?:wapas|vapas))\b",
    re.IGNORECASE,
)
NO_SUPPORT = (
    "Twiggy has no refunds, support desk or manager, so never send them to one. An order can be "
    "cancelled on its page until it leaves the restaurant. If the state block has no such order, "
    "say that you see none."
)
_MONEY = re.compile(
    r"\b(?:cash|cod|upi|gpay|paytm|pay|payment|card|discounts?|coupons?|promo\w*|offers?|vouchers?"
    r"|cashback)\b",
    re.IGNORECASE,
)
NO_MONEY = (
    "This app has no payment step, no discounts, offers or codes. If they ask, say so; never "
    "name a way to pay or a place to find an offer."
)
_SOME_VEG = re.compile(
    r"\b(?:one|two|three|four|some|half|ek|do|teen|\d+)\s+of\s+(?:us|them|em|my\s+\w+)\b"
    r"(?:\s+(?:is|are|r|s|eats?|only|a|pure)){0,3}\s+(?:veg|vegetarians?|vegans?|jains?)\b",
    re.IGNORECASE,
)
SOME_VEG = (
    "Only some of them are vegetarian or Jain. Do not search for that alone: offer a mix with "
    "something for them. What is in the cart stays."
)
_MORE_THAN_ONE = re.compile(r"\b(?:and|aur|also|plus|n)\b", re.IGNORECASE)
EACH_PART = (
    "They may ask for more than one thing: do or answer each, and say plainly which you could not."
)
THEIR_DISH = (
    "What they ask for someone else (veg, mild) is about that person's dish only. The rest of "
    "the cart stays as it is."
)


def some_are_veg(message: str) -> bool:
    """ "Dinner for four, two of us are veg": not everyone's dish has to be."""
    return _SOME_VEG.search(message) is not None


def reminders(message: str) -> str | None:
    """Rules that few messages need, for the turns that do."""
    said = [
        NO_NOTES if _TO_THE_KITCHEN.search(message) else None,
        NO_DRINKS if _DRINK.search(message) else None,
        AN_AI if _BOT.search(message) else None,
        NO_SUPPORT if _SUPPORT.search(message) else None,
        NO_MONEY if _MONEY.search(message) else None,
        SOME_VEG if some_are_veg(message) else None,
        THEIR_DISH if FOR_OTHER.search(message) else None,
    ]
    if _MORE_THAN_ONE.search(message):
        said.append(EACH_PART)
    return " ".join(filter(None, said)) or None


def _agrees(message: str) -> bool:
    return classify_reply(message) == "yes" or only_approves(message)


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
    in_cart: bool = False,
    asked_what: bool = False,
) -> bool:
    """Whether this message lets Genie put a dish in the cart.

    `names`: every dish on the menu. `wanted`: the food words asked for earlier in this chat,
    if they still stand. `in_cart`: the cart has dishes. `offered`: dishes were shown lately.
    `asked`: Genie's last words were a question. `asked_what`: one that named no dish ("what
    would you like?"), to which "yes" picks nothing."""
    if intent.kind == "reorder":
        return True
    opens = _OPEN.search(message) is not None and _THAT_ONE.search(message) is None
    food = any({w, w + "s", w.removesuffix("s")} & MENU_WORDS for w in request.words)
    if in_cart and intent.kind == "edit_cart":
        # "Make it two", "one more", "swap it for something milder". Not "and add something
        # sweet", nor "add raita", which no menu has.
        plain = not (opens or food)
        if _SWAPS.search(message) or (plain and _ONE_MORE.search(message)):
            return True
        if plain and _ADDS.search(message) is None:
            return True
    left = _LEFT_TO_GENIE.search(message) or _AGAIN.search(message)
    if left and _REFUSES.search(message[: left.start()]) is None:
        return True
    if (offered or asked) and _NOT_THAT.search(message) is None:
        picked = _TAKES_IT.search(message) is not None or _agrees(message)
        limits = request.limits.max_price is not None or request.limits.max_eta is not None
        new = opens and (bool(request.words) or limits)
        if asked_what and _agrees(message):
            return False
        if not new and (picked or (offered and intent.refers_to_previous)):
            return True
    if intent.kind == "question" and "?" in message:
        return False  # "is the pav bhaji spicy?"
    if names_a_dish(request, names):
        return True
    if _NOT_THAT.search(message):
        return False  # "nahi yaar, ye mehnga hai" turns down what was offered
    # "Try again", "anywhere is fine": the dish was named before, and nothing new is asked for.
    asked_for = [word for word in wanted if word not in FILLER]
    return not food and 1 <= len(dishes_called(asked_for, names)) <= A_FEW
