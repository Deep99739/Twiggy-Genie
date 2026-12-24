"""Classify a typed reply to an order preview as yes, no or other.

A "yes" here can place a real order (the chat route also checks that the previous turn
showed a preview whose confirmation is still active), so the rule is strict: after
normalising, every word of the message must be part of a yes. It is a phrase in `YES_PHRASES`,
or it is made only of yes words, one way of saying "order it", and words that add nothing
("ok chalo order kar do jaldi", see `_is_yes`), with chat shorthand spelt out first ("chl thik
h bhej de"). Anything else is "other": a yes with a condition ("yes but less spicy"), with any
word not known here, a question in any script ("yes?", "ok؟", "ok‽"), a repeat ("yes yes"), an
emoji alone, an empty message, and any reply carrying a character other than letters, digits,
spaces, `. ! , '` and the approving emoji 👍 ✅ 👌 beside a yes. That allowlist rules out every
emoticon and near variant (":(", ";(", "-_-", ":-[") and every other symbol ("yes 👎", "ok 🙂"),
at the cost of "ok :)" and "ok - go ahead" also being "other".

Steps: drop format characters, variation selectors and skin tones; turn any character
whose Unicode name says QUESTION or INTERROBANG into "?"; NFKC; lower-case; curly
apostrophes to '; check the allowlist; then `normalise` (punctuation to spaces, edge
apostrophes dropped, whitespace collapsed) and look the phrase up.
"""

import re
import unicodedata
from typing import Literal

Reply = Literal["yes", "no", "other"]

YES_PHRASES: frozenset[str] = frozenset(
    {
        # the brief's list
        "yes",
        "y",
        "yep",
        "yeah",
        "ok",
        "okay",
        "confirm",
        "go ahead",
        "place it",
        "do it",
        "haan",
        "haan ji",
        "ha",
        "theek hai",
        "kar do",
        "order kar do",
        # plain affirmations with nothing added
        "yes please",
        "ok go ahead",
        "okay go ahead",
        "yup",
        "sure",
        "confirmed",
        "place the order",
        "place order",
        "han",
        "ji haan",
        "haa",
        "thik hai",
    }
)

NO_PHRASES: frozenset[str] = frozenset(
    {
        # the brief's list
        "no",
        "nope",
        "cancel",
        "stop",
        "don't",
        "nahi",
        "mat karo",
        "not now",
        # plain refusals with nothing added
        "dont",
        "nah",
        "no thanks",
        "no thank you",
        "not yet",
        "nahin",
        "cancel it",
        "nhi",
        "nai",
        "leave it",
        "rehne do",
        "rehne de",
        "cancel kar do",
        "nahi yaar",
        "nahi bhai",
        "don't order",
    }
)

# How a yes is typed in a hurry, spelt out.
_SHORTHAND: dict[str, str] = {
    **dict.fromkeys(("krdo", "kardo", "krdoo"), "kar do"),
    **dict.fromkeys(("krde", "karde"), "kar de"),
    **dict.fromkeys(("kr", "karr"), "kar"),
    **dict.fromkeys(("kro", "kro"), "karo"),
    **dict.fromkeys(("thik", "thk", "teek", "tik", "theek"), "theek"),
    **dict.fromkeys(("h", "he", "hain"), "hai"),
    **dict.fromkeys(("chl", "chlo", "chal"), "chalo"),
    **dict.fromkeys(("hn", "hnn", "haa", "haanji"), "haan"),
    **dict.fromkeys(("bhejdo", "bhjdo"), "bhej do"),
    **dict.fromkeys(("mangwado", "mangvado"), "mangwa do"),
    **dict.fromkeys(("jldi", "jaldii"), "jaldi"),
    **dict.fromkeys(("yr", "yar", "yaarr"), "yaar"),
    **dict.fromkeys(("plz", "pls", "plzz", "plss"), "please"),
    **dict.fromkeys(("acha", "achha", "acchha"), "accha"),
    **dict.fromkeys(("nhi", "nahin"), "nahi"),
}
_DEVANAGARI: dict[str, str] = {
    **dict.fromkeys(("हाँ", "हां", "हा"), "haan"),
    **dict.fromkeys(("नहीं", "नही", "ना"), "nahi"),
    **dict.fromkeys(("रुको", "रुकिए", "रुक"), "ruko"),
    **{"जी": "ji", "ठीक": "theek", "है": "hai", "कर": "kar", "करो": "karo", "दो": "do"},
    **{"दीजिए": "dijiye", "दे": "de", "ऑर्डर": "order", "आर्डर": "order", "भेज": "bhej"},
    **{"मंगवा": "mangwa", "मत": "mat", "बस": "bas", "चलो": "chalo", "भाई": "bhai", "अभी": "abhi"},
    **{"प्लीज": "please", "प्लीज़": "please", "जल्दी": "jaldi", "कैंसल": "cancel", "अच्छा": "accha"},
}
_KAR = r"kar (?:do|de|dijiye|dena)|karo|kar"
# One way of saying "order it". The first kind says so in as many words.
_ORDERS = (
    rf"(?:order|confirm|place|book|final) (?:{_KAR})|(?:{_KAR}) order"
    r"|(?:bhej|mangwa|laga) (?:do|de|dijiye)|(?:place|confirm|book) (?:it|(?:the |my )?order)"
    r"|order (?:it|now)|final(?:i[sz]e)?(?: it)?|send it|go for it|go ahead|go|confirm|order"
)
_PARTS = re.compile(
    rf"(?P<go>{_ORDERS}|{_KAR}|do it)\b"
    r"|(?P<yes>yes|yep|yeah|yup|okay|ok|sure|confirmed|ji haan|haan ji|haan|han|ha|ji|theek hai)\b"
    r"|(?P<nod>accha|chalo|done|perfect|great|cool|alright)\b"
    r"|(?P<nothing>please|now|jaldi(?: se)?|fast|quickly|asap|bhai|bro|yaar|ab|abhi)\b"
)
_SAYS_TO_ORDER = re.compile(rf"\b(?:{_ORDERS})\b")

_APOSTROPHES = str.maketrans(
    {chr(0x2019): "'", chr(0x2018): "'", chr(0x02BC): "'", chr(0x2032): "'"}
)
_KEEP = {"?", "'"}
VARIATION_SELECTORS = range(0xFE00, 0xFE0F + 1)
SKIN_TONES = range(0x1F3FB, 0x1F3FF + 1)

# Approving emoji, allowed only beside a listed yes phrase ("yes 👍"). Any other symbol
# (👎, ❌, 🙄, even 🙂) makes the reply "other": a symbol may be a refusal or a doubt.
APPROVING_EMOJI: frozenset[str] = frozenset({chr(0x1F44D), chr(0x2705), chr(0x1F44C)})  # 👍 ✅ 👌

# The only punctuation a yes or no may carry, besides letters, digits and spaces. Anything
# else (":", "(", "-", "_", "/", "=", "~", dashes, brackets...) makes the reply "other", so
# no emoticon or near variant of one (":(", ";(", "-_-", ":-[") can ride along with a yes.
ALLOWED_PUNCTUATION: frozenset[str] = frozenset({".", "!", ",", "'"})


def _is_question_mark(char: str) -> bool:
    """Any script's question mark (؟ ¿ ⸮ ⁇ ❓ ...) or interrobang, by Unicode name."""
    name = unicodedata.name(char, "")
    return "QUESTION" in name or "INTERROBANG" in name


def _is_noise(char: str) -> bool:
    """Punctuation, format characters, variation selectors and skin-tone modifiers."""
    if char in _KEEP:
        return False
    if ord(char) in VARIATION_SELECTORS or ord(char) in SKIN_TONES:
        return True
    category = unicodedata.category(char)
    return category[0] == "P" or category == "Cf"


def _fold(text: str) -> str:
    text = "".join("?" if _is_question_mark(char) else char for char in text)
    return unicodedata.normalize("NFKC", text).lower().translate(_APOSTROPHES)


def normalise(text: str) -> str:
    """Fold question marks, case and apostrophes; drop punctuation; collapse whitespace.

    Symbols (emoji included) are kept, for `classify_reply` to judge.
    """
    text = "".join(" " if _is_noise(char) else char for char in _fold(text))
    return " ".join(word for word in (w.strip("'") for w in text.split()) if word)


def _strip_invisible(text: str) -> str:
    """Drop format characters (zero-width spaces, soft hyphens, joiners), variation
    selectors and skin-tone modifiers, which carry no meaning of their own."""
    return "".join(
        char
        for char in text
        if unicodedata.category(char) != "Cf"
        and ord(char) not in VARIATION_SELECTORS
        and ord(char) not in SKIN_TONES
    )


def only_approves(text: str) -> bool:
    """A thumbs-up and nothing else. It agrees to a suggestion. It never places an order: for
    that the user says so in words, or taps the button."""
    signs = [char for char in _strip_invisible(text) if not char.isspace()]
    return bool(signs) and all(char in APPROVING_EMOJI for char in signs)


def _in_latin(text: str) -> str:
    """Yes and no in Hindi script, in the letters the lists use. Other words stay as they are,
    and make the reply "other"."""
    return " ".join(_DEVANAGARI.get(word.strip("।.!,"), word) for word in text.split())


def classify_reply(text: str) -> Reply:
    folded = _fold(_in_latin(_strip_invisible(text)))
    if "?" in folded:
        return "other"
    approving = any(char in APPROVING_EMOJI for char in folded)
    if approving:
        folded = "".join(" " if char in APPROVING_EMOJI else char for char in folded)
    if any(
        not (char.isalnum() or char.isspace() or char in ALLOWED_PUNCTUATION) for char in folded
    ):
        return "other"
    phrase = normalise(folded)
    if not phrase:
        return "other"
    spelt = _spelt_out(phrase)
    if phrase in YES_PHRASES or _is_yes(spelt):
        return "yes"
    if (phrase in NO_PHRASES or spelt in NO_PHRASES or _is_no(spelt)) and not approving:
        return "no"
    return "other"


def _spelt_out(phrase: str) -> str:
    return " ".join(_SHORTHAND.get(word, word) for word in phrase.split())


_NO = frozenset({"no", "nope", "nah", "nahi", "stop", "cancel"})
_WITH_NO = frozenset(
    {"wait", "ruk", "ruko", "it", "that", "this", "abhi", "now", "please", "bhai", "yaar", "bro"}
    | {"arre", "arey", "mat", "karo", "kar", "do", "de", "don't", "dont", "order", "place"}
    | {"thanks", "chahiye"}
)


def _is_no(phrase: str) -> bool:
    """A refusal and nothing else: "no stop", "abhi cancel kar", "nahi yaar mat karo"."""
    words = phrase.split()
    return (
        len(set(words)) == len(words)
        and bool(_NO.intersection(words))
        and _NO.union(_WITH_NO).issuperset(words)
    )


def _is_yes(phrase: str) -> bool:
    """Whether every word is part of a yes: any of "yes" and "chalo", each once; at most one
    "order it"; and words that add nothing. "Chalo" and "please" alone are not a yes. "Na" is
    one more plea at the end ("kar do na") and a refusal anywhere else ("na karo")."""
    if phrase.endswith(" na"):
        phrase = phrase.removesuffix(" na")
    seen: list[tuple[str | None, str]] = []
    at = 0
    while at < len(phrase):
        part = _PARTS.match(phrase, at)
        if part is None:
            return False
        seen.append((part.lastgroup, part[0]))
        at = part.end() + 1  # the space after it
    kinds = [kind for kind, _ in seen]
    return (
        len(set(seen)) == len(seen) and kinds.count("go") <= 1 and ("go" in kinds or "yes" in kinds)
    )


_HOLDS = frozenset({"stop", "wait", "ruk", "ruko", "mat", "cancel", "don't", "dont"})


def says_stop(text: str) -> bool:
    """A no that calls a halt ("no stop", "ruko mat karo"), rather than turning down an offer."""
    said = _spelt_out(normalise(_in_latin(_strip_invisible(text)))).split()
    halts = set(said) <= _HOLDS | _WITH_NO | _NO and bool(_HOLDS.intersection(said))
    return halts and "?" not in _fold(text)


def says_to_order(text: str) -> bool:
    """A yes that names what to do ("ok order kar do"), so it needs no question before it."""
    if classify_reply(text) != "yes":
        return False
    said = _spelt_out(normalise(_in_latin(_strip_invisible(text))))
    return _SAYS_TO_ORDER.search(said) is not None
