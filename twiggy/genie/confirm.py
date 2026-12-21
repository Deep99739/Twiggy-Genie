"""Classify a typed reply to an order preview as yes, no or other.

A "yes" here can place a real order (the chat route also checks that the previous turn
showed a preview whose confirmation is still active), so the rule is strict: after
normalising, the whole message must equal a phrase in `YES_PHRASES` or `NO_PHRASES`.
Anything else is "other": a yes with a condition ("yes but less spicy"), a question
("yes?"), a repeat ("yes yes"), an emoji alone, or an empty message.

Normalising: NFKC; lower-case; curly apostrophes to '; every punctuation mark, symbol
(emoji included) and format character except "?" and the apostrophe becomes a space;
apostrophes at the edge of a word are dropped; whitespace collapses to single spaces.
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

_APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "′": "'"})
_KEEP = {"?", "'"}


def _is_noise(char: str) -> bool:
    """Punctuation, symbols (emoji, skin tones), format characters, variation selectors."""
    if char in _KEEP:
        return False
    category = unicodedata.category(char)
    return category[0] in "PS" or category == "Cf" or "︀" <= char <= "️"


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower().translate(_APOSTROPHES)
    text = "".join(" " if _is_noise(char) else char for char in text)
    return " ".join(word for word in (w.strip("'") for w in text.split()) if word)


def classify_reply(text: str) -> Reply:
    phrase = normalise(text)
    if not phrase or "?" in phrase:
        return "other"
    if phrase in YES_PHRASES:
        return "yes"
    if phrase in NO_PHRASES:
        return "no"
    return "other"
