"""The many ways people say "leave this out", rewritten into the few the parser reads.

`plain_wording` runs first on a whole sentence. "Peanuts make me sick", "nothing with egg in
it", "w/o dairy" and "free of nuts" all come out as "allergic to ..." or "without ...", which
`lexicon` and `query_diet` know what to do with. Hindi written in Devanagari comes out in the
Hinglish they read.

A list of phrases is never complete, so what no phrase here covers is read from the menu's side
(`mentions`): an allergen that no dish is named by is only ever mentioned to be avoided.
"""

import re
from collections.abc import Iterable

from twiggy.core.policy import ALLERGEN_NAMES, allergen_tags
from twiggy.core.query_diet import DISH_HEADS, MENU_WORDS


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
# In what is denied a comma starts something new: "no problem with egg, egg biryani".
_LIST_AND = rf"{_A}(?:\s+(?:and|or)\s+{_A}){{0,4}}+"
# "There was a problem with egg biryani yesterday" is about a dish.
_NOT_A_DISH = r"(?!\s+(?:biryani|fried|chicken|curry|masala|chikki|butter|tikka|order))"
_WHO = r"(?:me|us|him|her|them|(?:my|our)\s+\w+)"
_ILL = (
    r"(?:sick|ill|unwell|nauseous|hives|rash(?:es)?|itchy|itching|bloated|bloating|cramps|gas"
    r"|swell(?:\s+up)?|vomit|puke|migraines?|headaches?|acidity|(?:an?\s+)?(?:bad\s+|allergic\s+)?"
    r"(?:reactions?|allergy|allergies|trouble|problems?))"
)

_REWRITES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), new)
    for pattern, new in (
        # Chat shorthand: "150 k andr", "smth sweet", "kuch thnda".
        (r"\bk\s+(?=and[ae]?r\b|under\b|liye\b|upar\b|sath\b|bina\b)", "ke "),
        (r"\bandr\b", "andar"),
        (r"(?<=\d)\s*tk\b", " tak"),
        (r"\b(?:smth|smthn?g|sumthing|somthing|sth)\b", "something"),
        (r"\b(?:nythng|anythng|anythin)\b", "anything"),
        # "Sweet" is what they feel like, when nothing it could describe comes after it.
        (
            r"\b(?:the\s+)?sweet(?=\s*(?:$|[.,;!?]|(?:under|below|within|for|after|to|with|please|pls|now"
            r"|but|craving|cravings|options?|items?|stuff|things?)\b))",
            "dessert",
        ),
        # "Some paneer thing" asks for it. "He has an egg thing" is an allergy.
        (
            r"(?<!\bhave )(?<!\bhas )(?<!\bgot )(?<!\bhad )(?<!\bwith )\b(?:some|an?|any)\s+"
            r"(paneer|egg|prawns?|crab|fish|butter)\s+things?\b",
            r"\1",
        ),
        # Spelling.
        (r"\b(?:alerg|allerg|alleg|allreg|alarg|elerg)(?:ic|ik|c)\b", "allergic"),
        (r"\b(?:alerg|allerg|alleg|allreg|alarg|elerg)(?:y|ie|i)\b", "allergy"),
        (r"(?<!\w)w/o\b\.?", "without"),
        (r"\bpea\s+nut", "peanut"),
        (r"\bdiary\b(?!\s*milk\s*bar)", "dairy"),
        # How many will eat is not what to eat, nor a restaurant's number.
        (
            r"\b(?:for|(?:party|table|group|family|team)\s+of|feeds?|feeding|serves?)\s+(?:about\s+|around\s+"
            r"|all\s+)?\d{1,2}(?![\d,.]*\d)\b(?!\s*(?:hundred|thousand|sau|rupees|bucks|rs\b|/-|min|hour|km|star|%|k\b))"
            r"(?:\s+(?:people|persons?|guests|friends|pax|adults|kids|of\s+us))?",
            " ",
        ),
        (
            r"(?<![\w,.])(?<!\b[A-Z][a-z]\s)\d{1,3}\s+(?:people|persons?|guests|pax|adults|kids|of\s+us)\b"
            r"(?!\s+(?:say|says|want|wants|said))",
            " ",
        ),
        (r"\b(coconut|oat)\s+milk\b", r"\1"),
        (r"\b(?:zero|no|without(?:\s+any)?)\s+traces?\s+of\b", "no"),
        (
            rf"\b(?:leave|keep|take)\s+(?:the\s+|any\s+|all\s+)?({_LIST})\s+out\b(?:\s+of\s+(?:it|this|that))?",
            r"without \1 ,",
        ),
        (
            r"\b(?:a|some|any|one|get|him|her|me|us|want|for)\s+sweets?\b(?!\s+(?:\w+\s+)?\d|\s+(?:corner|cafe|tooth|dish|and))",
            "a dessert",
        ),
        # Whole diets.
        (
            r"\b(?:no|without(?:\s+any)?)\s+animal\s+products?\b|\bnothing\s+from\s+animals?\b",
            "vegan",
        ),
        (
            r"\b(?:veg|vegetarian)\b[^.;,]{0,12}?\b(?:but|and|who|though)\b[^.;,]{0,12}?\b(?:eats?|have|has"
            r"|ok\s+with|fine\s+with|includ\w+)\s+eggs?\b",
            "eggetarian",
        ),
        (r"\b(?:nothing|not|no)\s+(?:too\s+)?eggy\b", "no egg"),
        (r"\b(?:nothing|not|no)\s+(?:too\s+)?nutty\b", "no nuts"),
        (r"\b(?:nothing|not|no)\s+(?:too\s+)?(?:milky|cheesy|creamy|buttery)\b", "no dairy"),
        (r"\bdevoid\s+of\b", "without"),
        (r"\bmore\s+(\w+)[\s,]+less\s+\w+\b", r"\1"),
        (r"\bmeat[\s-]*(?:less|free)\b|\bveggie\b", "vegetarian"),
        (r"\bplant[\s-]*based\b", "vegan"),
        (
            r"\b(?:no|without|avoid|bina)\s+(?:onions?|pyaa?z)(?:\s*(?:,|&|/|\+|and|or|nor|no|without))*\s*(?:garlic|lehsun|lahsun)\b",
            " jain ",
        ),
        # "nothing with egg", "nothing at all that contains nuts"
        (
            r"\bnothing\s+(?:at\s+all\s+)?(?:that\s+(?:has|contains|includes|uses)|containing"
            r"|including|having|made\s+(?:with|of|from)|with)\b",
            "without",
        ),
        (rf"\b(?:any|every)thing\s+(?:but|except)\s+(?={_A})", "without "),
        (
            r"\bfree\s+(?:of|from)\b(?!\s+(?:any\s+)?(?:charge|cost|delivery|meetings?|work|office"
            r"|school|classes|class|now|today|tomorrow|\d))",
            "without",
        ),
        (
            r"\b(?:stay(?:ing)?|keep(?:ing)?|steer(?:ing)?)\s+(?:away|clear)\s+(?:from|of)\b",
            "avoid",
        ),
        (r"\b(?:leave|leaving|keep|take|taking|filter)\s+out\b|\b(?:omit|ditch|sans)\b", "without"),
        (
            rf"\b(?:hold|remove|exclude|excluding|minus)\s+(?:the\s+|any\s+|all\s+)?(?={_A}\s*(?:$|[.,;!?]|and\b|or\b))",
            "without ",
        ),
        # Symbols, and "key: value" as assistants write it.
        (rf"(?:(?<=\s)|^)[-!\u2212](?={_A})", " ; no "),
        (
            rf"({_LIST})\s*[:=]\s*(?:no|none|false|0|avoid|excluded?|not\s+allowed)\b",
            r"; without \1 ;",
        ),
        (r"\bw(?:ith)?\s?/?\s?out\b|\bwitho?u\b", "without"),
        (r"\ballergic\s+2\s+", "allergic to "),
        (rf"\b0\s+(?={_A})", "no "),
        (rf"\b(?:any|every)thing\s+other\s+than\s+(?={_A})", "without "),
        (rf"\b(?:zero|non)[\s-]*(?={_A})", "no "),
        # "react badly to", "an allergic reaction to", "sensitive to"
        (r"\breact(?:s|ed|ing)?(?:\s+\w+){0,2}?\s+to\b", "allergic to"),
        (
            r"\b(?:an?\s+)?(?:(?:allergic|bad|severe|serious|mild|terrible|strong)\s+){0,2}"
            r"(?:reactions?|sensitivity|sensitive|allergies|allergy)\s+(?:to|from|with)\b",
            "allergic to",
        ),
        (
            rf"\b(?:trouble|problems?|issues?)\s+(?:with|eating|digesting)\s+(?={_A}{_NOT_A_DISH})",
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
            rf"(?:(?:eat|ate|have|had|eats|has|eating|having|touch)\s+)?(?={_A}{_NOT_A_DISH})",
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
            rf"|affect|bother)s?\s+{_WHO}(?:['’]s)?(?:\s+(?:stomach|tummy))?",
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
            rf"({_LIST})\s+(?:khan[ea]\s+|kha\s+ke\s+|peen[ea]\s+)?se\s+(?:mujhe\s+|hume\s+|humein\s+)?(?:dikkat|diqqat|problem|pareshani"
            r"|takleef|taklif|reaction|allergy|allergic)(?:\s+(?:hai|hain|hoti|hota)){0,2}",
            r", allergic to \1 ,",
        ),
        (
            rf"({_LIST})\s+(?:ko\s+)?(?:chhod\w*|chod\s?ke|chodkar|hata\s?\w*|nikaal\w*|nikal\w*"
            r"|ke\s+(?:alawa|siva\w*|bagair|bagher))\b",
            r", without \1 ;",
        ),
        (rf"({_LIST})\s+(?:mana|band)\s+(?:hai|hain)\b", r", without \1 ,"),
        # Coeliac is a condition, not a food.
        (r"\bc(?:o?e|e)liacs?(?:\s+(?:disease|friendly|safe))?\b", ", allergic to gluten . "),
    )
)
# Nothing to leave out, though it sounds like it.
# "None" is the whole answer only if nothing follows: "allergies: no peanuts" names one.
_THAT_IS_ALL = r"(?=\s*(?:$|[-,.;!?|\n\])}]))"
_DENIALS = re.compile(
    rf"\b(?:(?:i|we|he|she|they|none\s+of\s+us|nobody|no\s+one)(?:['\u2019]?(?:m|re|s))?\s+)?"
    rf"(?:(?:am|are|is|have|has|do|does)\s*)?(?:not|n['\u2019]?t|no\s+longer|never)\s+"
    rf"(?:been\s+)?allergic\s+to\s+(?:{_LIST_AND}|anything)"
    rf"|\b(?:they|we|he|she)\s*(?:are|is)\s*n['\u2019]t\s+allergic(?:\s+to\s+(?:{_LIST_AND}|anything))?"
    rf"|\b(?:no|without(?:\s+any)?|zero)\s+(?:known\s+|food\s+|other\s+)?(?:{_LIST_AND}\s+)?allerg(?:y|ies)\b"
    r"(?!\s+to\b)"
    r"|\b(?:none\s+of\s+us|nobody|no\s+one)(?:\s+here)?\s+(?:has|have|is|with)\s+"
    r"(?:any\s+)?(?:an\s+)?allerg(?:y|ies|ic)\b"
    r"|\bno\s+(?:dietary\s+)?restrictions?\b"
    r"|\b(?:exclude|avoid|allergens?[\s_]to[\s_]avoid|exclude[\s_]allergens)\s*[:=]\s*(?:none|no|nil|n/a|na|\[\s*\])"
    rf"{_THAT_IS_ALL}"
    rf"|\ballerg(?:y|ies|ens?)\s*[:=]\s*(?:none|no|nil|n/a|na){_THAT_IS_ALL}"
    r"|\bdo\s*n['\u2019]?o?t\s+have\s+(?:any\s+)?allergies\b"
    rf"|\bno\s+(?:problems?|issues?)\s+with\s+{_LIST_AND}"
    rf"|{_LIST_AND}\s+(?:is|are)\s*(?:not|n['\u2019]t)\s+(?:a\s+|an\s+)?(?:problem|issue)s?\b"
    rf"|\b(?:do|does)(?:\s+not|n['\u2019]?t)\s+mind\s+{_LIST_AND}"
    rf"|{_LIST_AND}\s+se\s+(?:koi\s+)?(?:dikkat|problem|allergy|pareshani)\s+(?:nahi|nahin|nhi)(?:\s+hai)?"
    r"|\b(?:food\s+)?allerg(?:y|ies|ens?)\s*[-\u2013]?\s*none\b"
    r"|\bwhy\s+(?:is|are|was|were)(?:\s+not|n['\u2019]?t)\b|^\s*(?:is|are|was|were)n['\u2019]t\b"
    r"|\bnothing\s+special\b|\bnot\s+(?:large|regular|combo|small|big)\b"
    rf"|\bless\s+(?!than\b|spic|spice|of\b)(?!{_A})(?=[a-z])(?:rice|masala|gravy|oil|salt|sugar|sauce)\b"
    r"|\bcan(?:\s*not|['\u2019]?t)\s+(?:live|do|go|survive)\s+without\b"
    r"|\bcan(?:\s*not|['\u2019]?t)\s+get\s+enough\s+of\b"
    r"|\b(?:(?:wo|would|could|can)\s*n?['\u2019]?t|never|cannot)\s+say\s+no\s+to\b"
    rf"|\bnot\s+just\s+(?:any\s+|a\s+)?(?!{_A})[a-z]+\b"
    r"|\bwhy\s+(?:not|do\s*n['\u2019]?t\s+we)\b"
    # "if no prawn curry, fish fry", but not "if no egg in it"
    rf"|\bif\s+(?:(?:there\s+is|there['\u2019]s)\s+no|no|(?:you|they)\s+do\s*n['\u2019]?o?t\s+have)\b(?!\s+(?:any\s+)?{_A}{_NOT_A_DISH})"
    r"|\bno\s+(?:rush|hurry|worries|need|problem|issues?|doubt|idea|matter|special\s+\w+)\b"
    r"|\b(?:do\s*n['\u2019]?o?t|never)\s+(?:forget|wait|worry|hesitate|mind)\b|\bwithout\s+(?:waiting|delay)\b",
    re.IGNORECASE,
)

# "Eggs are fine", "ok with nuts", "sick of peanut chikki": unless something before it turns it
# round ("not ok with eggs", "I doubt nuts are fine").
# Not "can have dairy, nut and egg free".
_NO_MARK = (
    rf"(?!(?:(?:\s*[,&/+]\s*|\s+)(?:(?:and|or|nor|n|aur|ya)\s+)?{_A}){{0,8}}+"
    r"[\s-]*(?:free|less|allerg\w*|intoler\w*)\b)"
)
_ALLOWED = re.compile(
    rf"(?:^|(?<=[.;!?]\s)){_LIST}\s+(?:is|are)\s+(?:all\s+)?(?:fine|ok|okay|alright)\b"
    rf"|\b(?:fine|ok|okay|good|cool)\s+with\s+{_LIST_AND}"
    rf"|\bcan\s+(?:have|eat|take)\s+{_LIST_AND}{_NO_MARK}"
    rf"|\b{_LIST_AND}\s+lovers?\b"
    rf"|{_LIST_AND}\s+(?:chaleg[ai]|chalenge|theek\s+hai|chalta\s+hai)\b"
    rf"|{_LIST_AND}\s+(?:is|are)\s+(?:totally\s+|perfectly\s+)?(?:fine|ok|okay|no\s+problem|alright)\b"
    r"|\b(?:(?:sick|tired)\s+of|(?:bored|fed\s+up)\s+(?:of|with))\s+(?:the\s+)?[a-z]+(?:\s+(?!and\b|so\b|but\b)[a-z]+){0,2}(?=\s*[,.;])",
    re.IGNORECASE,
)
# Anywhere before it in the same part of the sentence: better to leave out food that was allowed
# than to serve what was not.
_TURNED_ROUND = re.compile(
    r"\b(?:not|never|no|none|hardly|if|unless|whether|doubt|nobody|nothing|cannot|cant|dont|isnt|arent"
    r"|nor|neither|when|only|avoid\w*|skip|without|exclud\w*|except|allerg\w*|intoler\w*)\b"
    r"|n['\u2019]t\b|\b(?:ca|wo|do|does|did|is|are|was|were|has|have|had|could|would|should|must)nt\b",
    re.IGNORECASE,
)

# "no allergies except eggs"
_BUT_THESE = re.compile(
    rf"\bno\s+(?:known\s+|food\s+|other\s+)?allergies\s+(?:but|except(?:\s+for)?|other\s+than|apart\s+from"
    rf"|besides)\s+(?={_A})",
    re.IGNORECASE,
)


# "not just nuts but eggs too"
_NOT_ONLY = re.compile(
    rf"\bnot\s+(?:just|only)\s+(?:to\s+)?({_LIST})\s+but\s+(?:also\s+)?(?:to\s+)?(?={_A})",
    re.IGNORECASE,
)


def _without_denials(text: str) -> str:
    """The sentence without what it says is no trouble."""

    def allowed(m: re.Match[str]) -> str:
        clause = re.split(r"[,.;!?]", text[: m.start()])[-1]
        return m[0] if _TURNED_ROUND.search(clause) else " "

    text = _NOT_ONLY.sub(r"\1 and ", _BUT_THESE.sub("allergic to ", text))
    text = _ALLOWED.sub(allowed, text)
    return _DENIALS.sub(" ", text)


# "allergic to gluten, another to dairy", "... and my daughter to dairy"
_ANOTHER_PERSON = re.compile(
    rf"(\ballergic\s+to\s+{_LIST})\s*(?:,|and|&|,\s*and|but)\s*(?:the\s+|my\s+|our\s+)?"
    rf"(?:\w+\s+){{1,2}}?(?:is\s+)?to\s+(?={_A})",
    re.IGNORECASE,
)
_ELISION = re.compile(rf"({_A})free\b", re.IGNORECASE)

# Words that say a sentence is about an allergy, and those that say there is none.
_ALLERGY = re.compile(
    r"\b(?:allerg\w*|anaphyla\w*|epipen|intoleran\w*|(?:bad|severe)\s+reaction)\b", re.IGNORECASE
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
    **dict.fromkeys(("मुझे", "मुझको", "चाहिए", "कुछ", "में", "को", "कोई"), " "),
    **{"एक": "ek", "दो": "do", "तीन": "teen", "चार": "char", "पांच": "paanch", "पाँच": "paanch"},
    **{"सौ": "sau", "हज़ार": "hazaar", "हजार": "hazaar", "ढाई": "dhai", "डेढ़": "dedh"},
    **dict.fromkeys(("खाने", "खाना"), "khane"),
    **dict.fromkeys(("गला", "गले"), "throat"),
    **dict.fromkeys(("सूज", "सूजन"), "swell"),
    **dict.fromkeys(("प्याज", "प्याज़"), "onion"),
    **dict.fromkeys(("लहसुन",), "garlic"),
    **dict.fromkeys(("भेजो", "मंगवा", "मँगवा", "दीजिए", "कृपया", "हम", "मेरे", "लिए"), " "),
}
_HINDI_WORD = re.compile(r"[\u0900-\u097F]+")


def unread_script(text: str) -> bool:
    """Whether some of the sentence is in letters that search does not read."""
    return any(c.isalpha() and ord(c) > 0x24F for c in _from_hindi(text))


def _from_hindi(text: str) -> str:
    return _HINDI_WORD.sub(lambda m: _DEVANAGARI.get(m[0], m[0]), text)


_LEAVING_OUT = re.compile(
    r"\b(?:allerg\w*|no|not|without|free|less|avoid\w*|al+erg\w*|neither|nor|zero|except|skip|hate|cant|dont|cannot|algy|nahin|nahii|nhi|nai|mat|bina|nahi|dikkat|sick|kills?"
    r"|hives|reaction|react)\b|n['\u2019]t\b",
    re.IGNORECASE,
)
# Names no other word is one slip away from, but for the few words below. The Hindi ones are
# short and close to common words ("andar" is "under", "ande" is "eggs"): not corrected here.
_LONG_NAMES = (
    *("peanut", "cashew", "almond", "walnut", "pistachio", "hazelnut", "groundnut", "macadamia"),
    *("dairy", "lactose", "gluten", "wheat", "shellfish", "seafood", "shrimp", "prawn", "lobster"),
    *("soybean", "coeliac", "yogurt"),
)
_SHORT_SLIPS = {
    **dict.fromkeys(("egs", "eggz", "eg", "eegs", "eggg"), "eggs"),
    **dict.fromkeys(("mlik", "milkk", "mik", "miilk"), "milk"),
    **dict.fromkeys(("dary", "diary", "dairi", "dariy", "dairly"), "dairy"),
    **dict.fromkeys(("nutz", "nutts", "nuuts"), "nuts"),
    **dict.fromkeys(("algy", "alergy", "alrgy", "allgy"), "allergy"),
    **dict.fromkeys(("cashewnut", "cashewnuts"), "cashew"),
}
_NOT_MISSPELT = MENU_WORDS | {
    *("daily", "daisy", "fairy", "hairy", "cheat", "wheaty", "wheel", "drawn", "brawn", "lactase"),
    *("mobster", "celia", "scrimp", "prawny"),
}


def _one_slip(a: str, b: str) -> bool:
    """Whether one letter added, dropped, changed or swapped with the next turns `a` into `b`."""
    if abs(len(a) - len(b)) > 1:
        return False
    i = next((k for k, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), min(len(a), len(b)))
    rest_a, rest_b = a[i:], b[i:]
    return (
        rest_a[1:] == rest_b
        or rest_a == rest_b[1:]
        or rest_a[1:] == rest_b[1:]
        or (rest_a[:2] == rest_b[1::-1] and rest_a[2:] == rest_b[2:])
    )


_QUOTES = re.compile(r"[\"\u201c\u201d\u2018*`]|(?<!\w)'|'(?!\w)")
_OPENING = re.compile(r"[\[({]")
_CLOSING = re.compile(r"[\])}]")


# "Cheez" is cheese in a list of what is refused and right before "nahi"; it is "thing" after a
# word that describes it: "doodh wali cheez nahi", "meat ki cheez nahi", "kuch aur cheez".
_CHEEZ = re.compile(
    r"(?<!\bkuch\saur\s)(?<!\bkoi\saur\s)\b(no|any|extra|the|or|and|nor|without|bina|avoid|to|aur|ya|of)\s+cheez\b"
    r"|([,&/+]\s*)cheez\b"
    r"|(?<!\bwali\s)(?<!\bwala\s)(?<!\bwale\s)(?<!\bki\s)(?<!\bke\s)(?<!\bka\s)(?<!\bbani\s)(?<!\bbana\s)"
    r"(?<!\bkoi\s)(?<!\baisi\s)(?<!\baur\s)\bcheez(?=\s+(?:nahi|nahin|nhi|mat|free|less|ke\s+bina|se\s+\w+)\b)",
    re.IGNORECASE,
)


def _read_cheez(text: str) -> str:
    if not _LEAVING_OUT.search(text):
        return text
    return _CHEEZ.sub(lambda m: f"{m[1]} cheese" if m[1] else f"{m[2] or ''}cheese", text)


def _spell_allergens(text: str) -> str:
    """ "No penuts": an allergen misspelt where something is being left out."""
    if not _LEAVING_OUT.search(text):
        return text

    def spelt(m: re.Match[str]) -> str:
        word = m[0].lower()
        single = word.removesuffix("s")
        if word in _NOT_MISSPELT or {word, single} & ALLERGEN_NAMES:
            return m[0]
        if word in _SHORT_SLIPS:
            return _SHORT_SLIPS[word]
        if len(single) < 5:
            return m[0]
        return next((name for name in _LONG_NAMES if _one_slip(single, name)), m[0])

    return re.sub(r"[A-Za-z]{2,14}", spelt, text)


# "Wo" is "without" in "biryani wo nuts", and "that" in "wo paneer wala de do". It is read as
# "without" right after a dish, before an allergen that nothing Hindi follows, and in any message
# without Hindi in it, however the allergen is spelt.
_WO = re.compile(
    rf"\bwo\b(?=\s+(?:(?:any|the|all|extra)\s+)*(?:(?P<what>{_LIST})(?:\s+(?P<after>\w+))?|\w))",
    re.IGNORECASE,
)
_HINDI = re.compile(
    r"\b(?:wal[aei]|hain?|dedo|de|kr?do|kar\s?do|nah[iy]n?|nhi|mat|mujhe|yaar|bhai|aur|kya|k[aei]|chalo?"
    r"|ac+h+a|thee?k|thik|mangwa\w*|bhej\w*|chahi\w*|dikha\w*|bata\w*|hata\w*|wahi|khan[aei]|tha|thi)\b",
    re.IGNORECASE,
)
_THAT_ONE = frozenset(
    {"wala", "wali", "wale", "hi", "bhi", "jo", "de", "do", "dedo", "dena", "nahi", "nhi", "mat"}
    | {
        "chahiye",
        "dikha",
        "dikhao",
        "bhej",
        "bhejo",
        "mangwa",
        "mangwao",
        "mil",
        "milega",
        "milegi",
    }
    | {"kitne", "kitna", "kaisa", "kaisi", "kahan", "tha", "thi", "hai", "h", "kya", "chalega"}
)
# "Prawn curry nahi milega?", "gulab jamun nahi hai kya?" ask for it. "Peanut nahi hai kya?" and
# "isme paneer nahi hai kya?" ask whether it is free of it, so there the "nahi" stays.
_IS_THERE = re.compile(
    r"(?P<of>\w+)\s+(?:nah[iy]n?|nhi|nai)\s+(?:(?:mil(?:eg[aei]|t[aei]|\s+rah[aei]|\s+sakt[aei])|bacha)\b"
    r"(?:\s+(?:kya|hai|h))*|(?:hai|h|he|hain)\s+kya\b)",
    re.IGNORECASE,
)
_IN_IT = re.compile(
    r"\b(?:is|us|in|un)?(?:me|mein|mai)\b|\bin\s+(?:it|this|that)\b|\ballerg", re.IGNORECASE
)
_ALSO_DISHES = frozenset(
    {"paneer", "egg", "eggs", "anda", "ande", "prawn", "prawns", "jhinga", "crab", "crabs", "kekda"}
)


def _that_or_without(m: re.Match[str]) -> str:
    before = next(iter(re.findall(r"\w+", m.string[max(0, m.start() - 30) : m.start()])[-1:]), "")
    before, after = before.lower(), (m["after"] or "").lower()
    if before.removesuffix("s") in DISH_HEADS or before in MENU_WORDS:
        return "without"
    if m["what"] is None:
        return m[0] if _HINDI.search(m.string) else "without"
    goes_on = after in _THAT_ONE or after.removesuffix("s") in DISH_HEADS or after in MENU_WORDS
    return m[0] if goes_on else "without"


def _asks_for(m: re.Match[str]) -> str:
    word = m["of"].lower()
    only_avoided = allergen_tags(word) is not None and word not in _ALSO_DISHES
    return m[0] if only_avoided else f"{m['of']} hai"


# "Don't remove the paneer", "paneer mat hatana": it is to stay.
_KEEPS = re.compile(
    rf"\b(?:do\s+not|don['\u2019]?t|never)\s+(?:remove|exclude|drop|skip|delete|take\s+out|leave\s+out)\s+"
    rf"(?:(?:the|my|any|that)\s+)?(?P<en>{_LIST})"
    rf"|(?P<hi>{_LIST})\s+(?:ko\s+)?(?:mat|nahi|nhi|na)\s+(?:ha?ta\w*|nikaa?l\w*|remove)\b(?:\s+karna)?",
    re.IGNORECASE,
)


def _this_or_that(text: str) -> str:
    text = _KEEPS.sub(lambda m: m["en"] or m["hi"], text)
    text = _WO.sub(_that_or_without, text)
    return text if _IN_IT.search(text) else _IS_THERE.sub(_asks_for, text)


def mentions_allergy(text: str) -> bool:
    return _ALLERGY.search(_without_denials(_from_hindi(text))) is not None


def plain_wording(text: str) -> str:
    """The sentence with everything to leave out said as "allergic to" or "without"."""
    text = _from_hindi(text).replace("\u0964", ". ").replace("\n", " . ")
    text = _QUOTES.sub(" ", _OPENING.sub(" ", _CLOSING.sub(" ; ", text))).replace("_", " ")
    text = _without_denials(_spell_allergens(_read_cheez(_this_or_that(text))))
    for pattern, new in _REWRITES:
        text = pattern.sub(new, text)
    text = _ELISION.sub(r"\1 free", text)
    for _ in range(4):  # each person after the first
        text, found = _ANOTHER_PERSON.subn(r"\1 , allergic to ", text)
        if not found:
            break
    return text
