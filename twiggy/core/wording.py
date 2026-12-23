"""The many ways people say "leave this out", rewritten into the few the parser reads.

`plain_wording` runs first on a whole sentence. "Peanuts make me sick", "nothing with egg in
it", "w/o dairy" and "free of nuts" all come out as "allergic to ..." or "without ...", which
`lexicon` and `query_diet` know what to do with. Hindi written in Devanagari comes out in the
Hinglish they read.

A list of phrases is never complete, so `mentions_reaction` tells the caller when a sentence is
about someone's body. If the parser then found nothing to leave out, the caller does not treat
an allergen in it as food to look for (`catalog.read_request`).
"""

import re
from collections.abc import Iterable
from difflib import get_close_matches

from twiggy.core.policy import ALLERGEN_NAMES


def _any_of(names: Iterable[str]) -> str:
    """One pattern for all the names, sharing their first letters, so that a word that is none
    of them is given up after a letter or two."""
    by_letter: dict[str, list[str]] = {}
    for name in names:
        by_letter.setdefault(name[:1], []).append(name[1:])
    parts = [
        re.escape(letter) + (_any_of(rest) if any(rest) else "")
        for letter, rest in sorted(by_letter.items())
        if letter
    ]
    joined = "(?:" + "|".join(parts) + ")"
    return joined + "?" if "" in by_letter else joined


# "nuts", "crabs", "groundnut"
_A = rf"\b{_any_of(ALLERGEN_NAMES)}(?:es|s)?\b"
# Never given back once read ("+"): what follows a list does not start inside it.
_LIST = rf"{_A}(?:(?:\s*[,&/+]\s*|\s+(?:and|or|nor|n|aur|ya)\s+){_A}){{0,8}}+"
_WHO = r"(?:me|us|him|her|them|(?:my|our)\s+\w+)"
_ILL = (
    r"(?:sick|ill|unwell|nauseous|hives|rash(?:es)?|itchy|itching|bloated|bloating|cramps|gas"
    r"|swell(?:\s+up)?|vomit|puke|migraines?|headaches?|acidity|(?:an?\s+)?(?:bad\s+|allergic\s+)?"
    r"(?:reactions?|allergy|allergies|trouble|problems?))"
)

_REWRITES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), new)
    for pattern, new in (
        # Spelling.
        (r"\b(?:alerg|allerg|alleg|allreg|alarg|elerg)(?:ic|ik|c)\b", "allergic"),
        (r"\b(?:alerg|allerg|alleg|allreg|alarg|elerg)(?:y|ie|i)\b", "allergy"),
        (r"(?<!\w)w/o\b\.?", "without"),
        (r"\bpea\s+nut", "peanut"),
        (r"\bdiary\b(?!\s*milk\s*bar)", "dairy"),
        # How many will eat is not what to eat, nor a restaurant's number.
        (
            r"\b(?:for|of|feeds?|feeding|serves?)\s+(?:about\s+|around\s+|all\s+)?\d{1,2}\b"
            r"(?!\s*(?:rupees|rs\b|/-|min|hour|km|star|%))(?:\s+(?:people|persons?|guests|friends"
            r"|pax|adults|kids|of\s+us))?",
            " ",
        ),
        (r"\b\d{1,3}\s+(?:people|persons?|guests|pax|adults|kids|of\s+us)\b", " "),
        # Whole diets.
        (r"\bmeat[\s-]*(?:less|free)\b|\bveggie\b", "vegetarian"),
        (r"\bplant[\s-]*based\b", "vegan"),
        (
            r"\b(?:no|without|avoid|bina)\s+onions?(?:\s*(?:,|&|/|\+|and|or|nor|no|without))*\s*garlic\b",
            " jain ",
        ),
        # "nothing with egg", "nothing at all that contains nuts"
        (
            r"\bnothing\s+(?:at\s+all\s+)?(?:that\s+(?:has|contains|includes|uses)|containing"
            r"|including|having|made\s+(?:with|of|from)|with)\b",
            "without",
        ),
        (rf"\b(?:any|every)thing\s+(?:but|except)\s+(?={_A})", "without "),
        (r"\bfree\s+(?:of|from)\b(?!\s+(?:any\s+)?(?:charge|cost|delivery))", "without"),
        (
            r"\b(?:stay(?:ing)?|keep(?:ing)?|steer(?:ing)?)\s+(?:away|clear)\s+(?:from|of)\b",
            "avoid",
        ),
        (r"\b(?:leave|leaving|keep)\s+out\b|\b(?:omit|remove|ditch|sans|hold)\b", "without"),
        (rf"\b(?:zero|non)[\s-]*(?={_A})", "no "),
        # "react badly to", "an allergic reaction to", "sensitive to"
        (r"\breact(?:s|ed|ing)?(?:\s+\w+){0,2}?\s+to\b", "allergic to"),
        (
            r"\b(?:an?\s+)?(?:(?:allergic|bad|severe|serious|mild|terrible|strong)\s+){0,2}"
            r"(?:reactions?|sensitivity|sensitive|allergies|allergy)\s+(?:to|from|with)\b",
            "allergic to",
        ),
        (
            rf"\b(?:trouble|problems?|issues?)\s+(?:with|eating|digesting)\s+(?={_A})",
            "allergic to ",
        ),
        # "my allergy is only peanuts", "allergies: dairy", "I have an allergy, shellfish"
        (
            r"\ballerg(?:y|ies|ens?)(?:\s*[:,=-]\s*|\s+(?:is|are|include|includes)\s+)"
            rf"(?:(?:only|just|mainly|to)\s+){{0,2}}(?={_A})",
            "allergic to ",
        ),
        # "sick if I eat prawns", "hives from cashews"
        (
            rf"\b{_ILL}\s+(?:if|when|whenever|after|from|with)\s+(?:(?:i|we|he|she|they)\s+)?"
            rf"(?:(?:eat|ate|have|had|eats|has|eating|having|touch)\s+)?(?={_A})",
            "allergic to ",
        ),
        # "whenever I have prawns", when a reaction follows
        (
            r"\b(?:if|when|whenever|every\s+time)\s+(?:i|we|he|she|they)\s+(?:eats?|ate|have|has|had)"
            rf"\s+({_LIST})(?=[^.;!?]{{0,60}}\b(?:{_ILL}|swells?|throat|hospital|breathe))",
            r"allergic to \1 ,",
        ),
        # "peanuts make me sick", "nuts will kill me", "eggs are not allowed"
        (
            rf"({_LIST})\s+(?:(?:always|really|just|usually|will|would|can|could|might|may|do|does)"
            rf"\s+){{0,2}}(?:makes?|made|gives?|gave|causes?|caused)\s+(?:{_WHO}\s+)?"
            rf"(?:(?:feel|very|really|so|a|an|get)\s+){{0,2}}{_ILL}\b",
            r", allergic to \1 ,",
        ),
        (
            rf"({_LIST})\s+(?:(?:will|would|can|could|might|may)\s+)?(?:kill|upset|trigger|hurt"
            rf"|affect|bother)s?\s+{_WHO}(?:\s+(?:stomach|tummy))?",
            r", allergic to \1 ,",
        ),
        (
            rf"({_LIST})\s+(?:does|do)(?:\s+not|n['\u2019]?t)\s+(?:agree|sit|go)(?:\s+well)?"
            rf"\s+with\s+{_WHO}",
            r", allergic to \1 ,",
        ),
        (
            rf"({_LIST})\s+(?:(?:is|are)\s+)?(?:not\s+allowed|banned|forbidden|off[\s-]limits?)\b",
            r", without \1 ,",
        ),
        (rf"({_LIST})\s+(?:problems?|issues?|sensitivity|trouble)\b", r"allergic to \1 ,"),
        (
            rf"({_LIST})\s+(?:is|are)\s+(?:(?:strictly|completely|totally|absolutely|a|an|big|very)"
            r"\s+){0,2}(?:off[\s-]limits?|not\s+(?:allowed|ok|okay|fine|good\s+for\s+\w+|an\s+option)"
            r"|banned|forbidden|no[\s-]go|dangerous|deadly|poison(?:ous)?|bad\s+for\s+\w+"
            r"|(?:problem|issue)s?(?:\s+for\s+\w+(?:\s+\w+)?)?)",
            r", without \1 ,",
        ),
        # Hinglish: "moongfali se dikkat hai", "anda mana hai"
        (
            rf"({_LIST})\s+se\s+(?:mujhe\s+|hume\s+|humein\s+)?(?:dikkat|diqqat|problem|pareshani"
            r"|takleef|taklif|reaction|allergy|allergic)(?:\s+(?:hai|hain|hoti|hota)){0,2}",
            r", allergic to \1 ,",
        ),
        (rf"({_LIST})\s+(?:mana|band)\s+(?:hai|hain)\b", r", without \1 ,"),
        # Coeliac is a condition, not a food.
        (r"\bc(?:o?e|e)liacs?(?:\s+(?:disease|friendly|safe))?\b", ", allergic to gluten . "),
    )
)
# "allergic to gluten, another to dairy", "... and my daughter to dairy"
_ANOTHER_PERSON = re.compile(
    rf"(\ballergic\s+to\s+{_LIST})\s*(?:,|and|&|,\s*and|but)\s*(?:the\s+|my\s+|our\s+)?"
    rf"(?:\w+\s+){{1,2}}?(?:is\s+)?to\s+(?={_A})",
    re.IGNORECASE,
)
_ELISION = re.compile(rf"({_A})free\b", re.IGNORECASE)

# Words that say a sentence is about somebody's body, whatever else it says.
_REACTION = re.compile(
    r"\b(?:allerg\w*|anaphyla\w*|epipen|intoleran\w*|hives|rash(?:es)?|react(?:s|ion|ions)?"
    r"|throat|swell\w*|hospital\w*|sick(?!\s+of)|vomit\w*|dikkat|takleef|kills?)\b",
    re.IGNORECASE,
)

# Hindi in Devanagari, for the words a food request is made of.
_DEVANAGARI: dict[str, str] = {
    **dict.fromkeys(("मूंगफली", "मूँगफली"), "moongfali"),
    **dict.fromkeys(("अंडा", "अंडे", "अण्डा", "अण्डे", "अंडों"), "anda"),
    **dict.fromkeys(("झींगा", "झींगे"), "jhinga"),
    **dict.fromkeys(("काजू",), "kaju"),
    **dict.fromkeys(("बादाम",), "badam"),
    **dict.fromkeys(("मेवा", "मेवे", "नट्स", "नट"), "nuts"),
    **dict.fromkeys(("दूध",), "doodh"),
    **dict.fromkeys(("दही",), "dahi"),
    **dict.fromkeys(("मक्खन",), "makhan"),
    **dict.fromkeys(("पनीर",), "paneer"),
    **dict.fromkeys(("डेयरी",), "dairy"),
    **dict.fromkeys(("गेहूं", "गेहूँ", "ग्लूटेन", "मैदा"), "gehun"),
    **dict.fromkeys(("सोया",), "soya"),
    **dict.fromkeys(("मछली",), "machli"),
    **dict.fromkeys(("मांस",), "meat"),
    **dict.fromkeys(("चिकन", "मुर्गा"), "chicken"),
    **dict.fromkeys(("मटन",), "mutton"),
    **dict.fromkeys(("बिरयानी",), "biryani"),
    **dict.fromkeys(("डोसा",), "dosa"),
    **dict.fromkeys(("इडली",), "idli"),
    **dict.fromkeys(("चावल",), "chawal"),
    **dict.fromkeys(("करी",), "curry"),
    **dict.fromkeys(("पराठा", "पराठे"), "paratha"),
    **dict.fromkeys(("चाट",), "chaat"),
    **dict.fromkeys(("थाली",), "thali"),
    **dict.fromkeys(("मिठाई", "मीठा"), "mithai"),
    **dict.fromkeys(("नूडल्स",), "noodles"),
    **dict.fromkeys(("एलर्जी", "ऐलर्जी"), "allergy"),
    **dict.fromkeys(("नहीं", "नही", "मत"), "nahi"),
    **dict.fromkeys(("बिना",), "bina"),
    **dict.fromkeys(("के", "का", "की"), "ke"),
    **dict.fromkeys(("से",), "se"),
    **dict.fromkeys(("है", "हैं"), "hai"),
    **dict.fromkeys(("और",), "aur"),
    **dict.fromkeys(("या",), "ya"),
    **dict.fromkeys(("शाकाहारी",), "vegetarian"),
    **dict.fromkeys(("तीखा", "तीखी", "मसालेदार"), "teekha"),
    **dict.fromkeys(("कम",), "kam"),
    **dict.fromkeys(("तक",), "tak"),
    **dict.fromkeys(("रुपये", "रुपए", "रूपये"), "rupaye"),
    **dict.fromkeys(("सस्ता", "सस्ती"), "sasta"),
    **dict.fromkeys(("मुझे", "मुझको", "चाहिए", "कुछ", "एक", "दो", "में", "को", "कोई"), " "),
    **dict.fromkeys(("खाना", "भेजो", "मंगवा", "मँगवा", "दीजिए", "कृपया", "हम", "मेरे", "लिए"), " "),
}
_HINDI_WORD = re.compile(r"[\u0900-\u097F]+")


def unread_script(text: str) -> bool:
    """Whether some of the sentence is in letters that search does not read."""
    return any(c.isalpha() and ord(c) > 0x24F for c in _from_hindi(text))


def _from_hindi(text: str) -> str:
    return _HINDI_WORD.sub(lambda m: _DEVANAGARI.get(m[0], m[0]), text)


_LEAVING_OUT = re.compile(
    r"\b(?:allerg\w*|no|not|without|free|less|avoid\w*|except|skip|hate|bina|nahi|dikkat|sick|kills?"
    r"|hives|reaction|react)\b|n['\u2019]t\b",
    re.IGNORECASE,
)
_LONG_NAMES = sorted(n for n in ALLERGEN_NAMES if len(n) >= 5 and " " not in n)
_NOT_MISSPELT = frozenset({"creamy", "cheesy", "buttery", "nutty", "better", "wheel", "cheers"})


def _spell_allergens(text: str) -> str:
    """ "No penuts": an allergen misspelt where something is being left out."""
    if not _LEAVING_OUT.search(text):
        return text

    def spelt(m: re.Match[str]) -> str:
        word = m[0].lower()
        single = word.removesuffix("s")
        if word in _NOT_MISSPELT or {word, single} & ALLERGEN_NAMES:
            return m[0]
        close = get_close_matches(single, _LONG_NAMES, n=1, cutoff=0.86)
        return close[0] if close else m[0]

    return re.sub(r"[A-Za-z]{5,14}", spelt, text)


def mentions_reaction(text: str) -> bool:
    return _REACTION.search(_from_hindi(text)) is not None


def plain_wording(text: str) -> str:
    """The sentence with everything to leave out said as "allergic to" or "without"."""
    text = _from_hindi(text).replace("\u0964", ". ").replace("\n", " . ")
    text = _spell_allergens(text)
    for pattern, new in _REWRITES:
        text = pattern.sub(new, text)
    text = _ELISION.sub(r"\1 free", text)
    for _ in range(4):  # each person after the first
        text, found = _ANOTHER_PERSON.subn(r"\1 , allergic to ", text)
        if not found:
            break
    return text
