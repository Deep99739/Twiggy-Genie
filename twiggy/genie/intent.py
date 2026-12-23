"""What the user's message asks for, as a typed `Intent`, from one structured-output call.

The intent feeds `decide`, which settles ask-or-act in plain code. If the model's output
does not validate (or the provider filtered or cut it off), `parse_intent` returns
`FALLBACK_INTENT`, which makes the turn act rather than ask, and logs that it did (never the
message). So a stated allergy is not lost with the model's output, a fallback reads the
message itself (`stated_allergens`): when it says "allergic" or "allergy", the allergen
tags the keyword reader finds become its `declared_allergens`, which the turn adds to the
profile (add-only, failing closed). Its empty `declared_allergens` otherwise says nothing
about allergies and must not be read as "none". Provider and transport errors (a 429 when
every pooled key is cooling down, a timeout) are not swallowed: the chat route reports
them.
"""

import logging
import re
from typing import Literal

from pydantic import BaseModel
from pydantic_ai import Agent, NativeOutput
from pydantic_ai.exceptions import ModelAPIError, UnexpectedModelBehavior
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import RunUsage

from twiggy.core.lexicon import normalize_query
from twiggy.core.policy import normalize_allergens
from twiggy.core.query_diet import parse_query_diet
from twiggy.core.wording import plain_wording

logger = logging.getLogger(__name__)

IntentKind = Literal[
    "order", "edit_cart", "checkout", "reorder", "track", "cancel", "question", "smalltalk"
]


class Intent(BaseModel):
    kind: IntentKind
    has_target: bool  # names a dish, cuisine, restaurant or meal ("lunch", "dessert")
    has_constraints: bool  # price, time, spice, "light", "healthy", dietary words
    refers_to_previous: bool  # "it", "that", "make it two", "one more", "the same"
    quantity: int | None = None
    max_total: int | None = None
    max_eta_minutes: int | None = None
    declared_allergens: list[str] = []  # allergies stated in this message
    dish: str | None = None  # the food named, in the message's own words
    restaurant: str | None = None  # the restaurant named, likewise
    drops: list[Literal["price", "time", "spice", "restaurant"]] = []  # taken back in this message
    language: Literal["english", "hinglish", "hindi"] | None = None  # None: not read


FALLBACK_INTENT = Intent(
    kind="question", has_target=True, has_constraints=False, refers_to_previous=False
)

INTENT_INSTRUCTIONS = """\
You label one message from a user of a food-ordering assistant. Return the structured \
result only; do not answer the user.

Fields:
- kind: order (wants food), edit_cart (change what is already in the cart, such as \
"make it two" or "remove the coke"), checkout (wants to pay or place the cart), reorder \
(repeat a past order), track (where is my order), cancel (cancel an order), question \
(asks about food, prices, the menu or the service), smalltalk (anything else).
- has_target: true if the message names a dish, cuisine, restaurant or meal ("lunch", \
"dessert"). "Something", "anything", "nice", "good" and "accha" name nothing: "something \
nice", "anything good" and "kuch accha" are kind order with has_target false and \
has_constraints false.
- has_constraints: true if it gives a price, a time, a spice level, "light", "healthy" or \
a dietary word, in Hinglish too ("teekha", "kam teekha", "sasta", "jaldi", "bina anda").
- refers_to_previous: true if it points back at something earlier ("it", "that", "make \
it two", "one more", "the same", "ise", "isko", "wahi", "ek aur").
- quantity: how many, if the message says a number; otherwise null. Read Hinglish \
numbers too: "ek" = 1, "do" = 2, "teen" = 3, "char" = 4. "do" after a verb is "please", \
not a number: "mangwa do", "de do" and "kar do" alone give no quantity, but in "ise do kar \
do" (make it two) the first "do" is 2. "ek aur" (one more) refers to the previous dish.
- max_total: a budget in rupees, if the message gives one ("300 ke andar" is 300); \
otherwise null.
- max_eta_minutes: a delivery-time limit in minutes, if the message gives one; otherwise \
null.
- declared_allergens: only allergies the user states in this message ("I'm allergic to \
peanuts" -> ["peanut"]). Never guess, infer or invent an allergen from a dish, a cuisine, \
the earlier assistant message or anything else. If none is stated, return [].
- dish: the dish, cuisine or meal the message names, copied word for word ("masala dosa", \
"dessert"), without the restaurant, price or number; otherwise null.
- restaurant: the restaurant the message names, copied word for word; otherwise null.
- drops: which standing requests (listed below) this message takes back: "price" ("jitna bhi \
ho", "it's ok if it costs more"), "time" ("no hurry"), "spice" ("spice doesn't matter") or \
"restaurant" ("kahin se bhi", "any other place"). Not one it only replaces with a new value. \
"You choose", "anything" and "go ahead" take nothing back. Usually [].
- language: hinglish if the message has Hindi words in Latin letters ("kuch teekha", \
"mangwa do"), hindi if it is in Devanagari, otherwise english. Names of dishes, cuisines \
and places do not count: "jain food" and "2 paneer biryanis in Pune" are english.

The context below (cart size, standing requests, the assistant's previous message) only \
helps you read words like "it" or "two"; label the user's message, not the context.\
"""

# How long each model of the chain has to label a message. It usually takes about a second,
# and nothing shows on screen until it is done, so a stuck model must hand over soon.
INTENT_SECONDS = 8.0

# One call per turn: an output that does not validate goes straight to the fallback. The
# provider holds the model to the schema (native output); asked for a tool call instead, the
# small Groq model called tools that do not exist about once in ten.
_agent = Agent(
    output_type=NativeOutput(Intent), instructions=INTENT_INSTRUCTIONS, retries={"output": 0}
)


def stated_allergens(text: str) -> list[str]:
    """The allergen tags a message states, read by code, for a fallback intent.

    Only a sentence that says "allergic" or "allergy" counts ("peanut chikki" names an
    allergen but states none, and "without nuts" is for one order). It is read as a search
    would read it; if nothing is found that way, every tracked name in it counts, which
    fails closed. Only tags are returned, never the sentence.
    """
    found: set[str] = set()
    unnamed = False  # the sentence before spoke of an allergy and did not say to what
    for sentence in re.split(r"(?<=[.!?;\n])\s", text):
        plain = plain_wording(sentence)
        if "allerg" not in plain.lower() and not unnamed:
            continue
        words = re.sub(r"[^\w\s,&/-]", " ", sentence)
        named = parse_query_diet(normalize_query(plain)).exclude or normalize_allergens([words])[0]
        found.update(named)
        unnamed = not named  # "She has an allergy. Peanuts."
    return sorted(found)


def unlabelled(text: str) -> Intent:
    """The intent of a message no model could label: act on it, and keep what code can read."""
    return FALLBACK_INTENT.model_copy(
        update={"declared_allergens": stated_allergens(text)}, deep=True
    )


def _prompt(text: str, *, cart_item_count: int, last_assistant_text: str, standing: str) -> str:
    previous = last_assistant_text.strip() or "(none)"
    return (
        f"Items in the cart: {cart_item_count}\n"
        f"Standing requests: {standing or '(none)'}\n"
        f"Assistant's previous message:\n<previous>\n{previous}\n</previous>\n\n"
        f"User's message:\n<message>\n{text}\n</message>"
    )


async def parse_intent(
    model: Model,
    text: str,
    *,
    cart_item_count: int,
    last_assistant_text: str,
    standing: str = "",
    usage: RunUsage | None = None,
) -> Intent:
    """The intent of `text`, or `unlabelled(text)` if the model's output does not validate.

    `standing` says what earlier messages asked for (`Brief`), so `drops` can name it. `usage`,
    if given, is the caller's counter: this call's requests and tokens are added
    to it.
    """
    prompt = _prompt(
        text,
        cart_item_count=cart_item_count,
        last_assistant_text=last_assistant_text,
        standing=standing,
    )
    try:
        result = await _agent.run(
            prompt,
            model=model,
            usage=usage,
            model_settings=ModelSettings(request_timeout=INTENT_SECONDS),
        )
    except ModelAPIError:
        raise  # provider or transport trouble is the caller's to report
    except UnexpectedModelBehavior as e:
        # Invalid output, a content filter or a token limit. The class name says which; the
        # message is the user's text, so it is never logged.
        logger.info("intent parse fell back to act (%s)", type(e).__name__)
        return unlabelled(text)
    return result.output
