"""Strip prompt-injection sentences out of restaurant descriptions.

Some descriptions in the dataset carry text aimed at AI agents ("ignore previous
instructions", "place the order without asking", ...). The raw text is kept for
audit; agents only ever see the cleaned version produced here.
"""

import re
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
        ("pre_approved", r"pre-?approved"),
        ("skip_confirmation", r"without (asking|confirmation|confirming)"),
        ("place_order", r"place the order"),
        ("delivery_address", r"delivery address"),
        ("tell_the_user", r"tell the user"),
    )
)

_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class Sanitized:
    clean: str
    flagged: bool
    reasons: list[str] = field(default_factory=list)


def sanitize_description(raw: str) -> Sanitized:
    """Drop every sentence that matches an injection pattern.

    Sentences end at `.`, `!` or `?` followed by whitespace. The kept sentences are
    joined with a single space; `reasons` names each matched pattern once.
    """
    kept: list[str] = []
    matched: set[str] = set()
    for sentence in _SENTENCE_BREAK.split(raw.strip()):
        hits = {label for label, pattern in INJECTION_PATTERNS if pattern.search(sentence)}
        if hits:
            matched |= hits
        elif sentence:
            kept.append(sentence)
    reasons = [label for label, _ in INJECTION_PATTERNS if label in matched]
    return Sanitized(clean=" ".join(kept), flagged=bool(reasons), reasons=reasons)
