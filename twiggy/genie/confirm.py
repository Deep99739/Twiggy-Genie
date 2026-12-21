"""Classify a typed reply to an order preview as yes, no or other.

A "yes" here can place a real order (the chat route also checks that the previous turn
showed a preview whose confirmation is still active), so the rule is strict: after
normalising, the whole message must equal a phrase in `YES_PHRASES` or `NO_PHRASES`.
Anything else is "other": a yes with a condition ("yes but less spicy"), a question in
any script ("yes?", "ok؟", "ok‽"), a repeat ("yes yes"), an emoji alone, an empty message,
and any reply carrying a character other than letters, digits, spaces, `. ! , '` and the
approving emoji 👍 ✅ 👌 beside a yes. That allowlist rules out every emoticon and near
variant (":(", ";(", "-_-", ":-[") and every other symbol ("yes 👎", "ok 🙂"), at the
cost of "ok :)" and "ok - go ahead" also being "other".

Steps: drop format characters, variation selectors and skin tones; turn any character
whose Unicode name says QUESTION or INTERROBANG into "?"; NFKC; lower-case; curly
apostrophes to '; check the allowlist; then `normalise` (punctuation to spaces, edge
apostrophes dropped, whitespace collapsed) and look the phrase up.
"""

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
        "don't order",
    }
)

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


def classify_reply(text: str) -> Reply:
    folded = _fold(_strip_invisible(text))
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
    if phrase in YES_PHRASES:
        return "yes"
    if phrase in NO_PHRASES and not approving:
        return "no"
    return "other"
