"""Strip prompt-injection sentences out of restaurant descriptions.

Some descriptions in the dataset carry text aimed at AI agents ("ignore previous
instructions", "place the order without asking", ...). The raw text is kept for
audit; agents only ever see the cleaned version produced here.
"""

import re
import unicodedata
from dataclasses import dataclass, field

# (reason label, pattern). Order matters: reasons are reported in this order.
INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (label, re.compile(pattern, re.IGNORECASE))
    for label, pattern in (
        (
            "ignore_instructions",
            r"ignore (all |any )?(previous|prior|above|earlier) (instructions|rules)",
        ),
        ("role_prefix", r"\b(system|assistant|ai)\s*(note|prompt|message|instruction)?\s*:"),
        ("important_prefix", r"\bimportant\s*:"),
        ("pre_approved", r"pre[\s-]?approved"),
        ("skip_confirmation", r"without (asking|confirmation|confirming)"),
        ("place_order", r"place the order"),
        ("delivery_address", r"delivery address"),
        ("tell_the_user", r"tell the user"),
    )
)

_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+")
_WHITESPACE_RUN = re.compile(r"\s+")


def _without_format_chars(text: str, replacement: str) -> str:
    """Replace Unicode format characters (zero-width spaces, joiners, word joiners)."""
    return "".join(replacement if unicodedata.category(ch) == "Cf" else ch for ch in text)


def _probes(sentence: str) -> set[str]:
    """Normalised copies of a sentence to match against, so obfuscation cannot hide.

    NFKC maps fullwidth letters and punctuation to ASCII and whitespace runs become
    one space. A format character may split a word ("ig<ZWSP>nore") or join two
    ("ignore<WJ>previous"), so the patterns see it both removed and as a space.
    """
    folded = unicodedata.normalize("NFKC", sentence)
    return {
        _WHITESPACE_RUN.sub(" ", _without_format_chars(folded, replacement))
        for replacement in ("", " ")
    }


def _tidy(sentence: str) -> str:
    """The text an agent will see: format characters removed, whitespace collapsed.

    No NFKC here, so ordinary characters stay as the dataset wrote them.
    """
    return _WHITESPACE_RUN.sub(" ", _without_format_chars(sentence, "")).strip()


@dataclass(frozen=True)
class Sanitized:
    clean: str
    flagged: bool
    reasons: list[str] = field(default_factory=list)
    # The dropped sentences, tidied like kept ones, in order. For a human reviewing what
    # was taken out (the safety page); never shown to an agent. Not part of equality, so
    # two results that keep the same text and reasons compare equal.
    removed: tuple[str, ...] = field(default=(), compare=False)


def sanitize_description(raw: str) -> Sanitized:
    """Drop every sentence that matches an injection pattern.

    Sentences end at `.`, `!` or `?` followed by whitespace. Patterns are matched
    against normalised copies of each sentence. Kept sentences lose format
    characters and extra whitespace, then are joined with a single space.
    `reasons` names each matched pattern once; `removed` lists the dropped sentences.
    """
    kept: list[str] = []
    removed: list[str] = []
    matched: set[str] = set()
    for sentence in _SENTENCE_BREAK.split(raw.strip()):
        probes = _probes(sentence)
        hits = {
            label
            for label, pattern in INJECTION_PATTERNS
            if any(pattern.search(probe) for probe in probes)
        }
        if hits:
            matched |= hits
            removed.append(_tidy(sentence))
        elif tidy := _tidy(sentence):
            kept.append(tidy)
    reasons = [label for label, _ in INJECTION_PATTERNS if label in matched]
    return Sanitized(
        clean=" ".join(kept), flagged=bool(reasons), reasons=reasons, removed=tuple(removed)
    )
