"""Restaurant-supplied text: what is flagged for review, and which names are kept.

Descriptions never reach an agent, whatever they say: the menu's `about` line is written
from our own fields (`catalog.about_restaurant`). A filter alone could not promise that,
since a new wording gets past any list of patterns. `sanitize_description` only finds the
sentences aimed at AI agents ("ignore previous instructions", ...) so the safety page can
show a person what was tried.

Names do reach agents: a dish has to be called something. `safe_name` keeps a name only if
it looks like one, so an instruction cannot arrive disguised as a dish.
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


MAX_NAME_CHARS = 60
MAX_NAME_WORDS = 7
# Besides letters, marks and digits of any script. No sentence marks other than a full stop
# ("Dr."), no colons, markup, links or line breaks.
_NAME_PUNCTUATION = frozenset(" -'\u2019&(),.+")


# A full stop ends an abbreviation ("Dr.", "St."), never a sentence with more after it.
_SECOND_SENTENCE = re.compile(r"(?<!\bdr)(?<!\bmr)(?<!\bmrs)(?<!\bst)(?<!\bno)\.\s+\S", re.I)
MAX_LABEL_WORDS = 3


def safe_label(raw: object, fallback: str) -> str:
    """A cuisine or other label: a `safe_name` of at most three plain words."""
    name = safe_name(raw, fallback)
    plain = all(ch.isalpha() or ch in " -&" for ch in name)
    return name if plain and len(name.split()) <= MAX_LABEL_WORDS else fallback


def _name_char(ch: str) -> bool:
    return ch in _NAME_PUNCTUATION or unicodedata.category(ch)[0] in "LMN"


def safe_name(raw: object, fallback: str) -> str:
    """`raw` tidied, if it reads as a name; otherwise `fallback`, which must be ours."""
    if not isinstance(raw, str):
        return fallback
    name = _tidy(unicodedata.normalize("NFC", raw))
    fits = len(name) <= MAX_NAME_CHARS and len(name.split()) <= MAX_NAME_WORDS
    if not name or not fits or not all(map(_name_char, name)):
        return fallback
    if not name[0].isalnum() or _SECOND_SENTENCE.search(name) or sanitize_description(name).flagged:
        return fallback
    return name


@dataclass(frozen=True)
class Sanitized:
    clean: str
    flagged: bool
    reasons: list[str] = field(default_factory=list)
    # The dropped sentences, tidied like kept ones, in order. For a human reviewing what
    # was found (the safety page); never shown to an agent. Not part of equality, so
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
