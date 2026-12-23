"""Regression corpus for the diet and allergen words read out of a search query.

Each row is (query, excluded allergens, veg_only, jain_only, food words, not applied).
The parser only narrows a search; the saved profile always applies on top of it.
"""

import pytest

from twiggy.core.lexicon import normalize_query
from twiggy.core.query_diet import parse_query_diet

NUTS = {"peanut", "tree_nut"}

CORPUS: list[tuple[str, set[str], bool, bool, list[str], list[str]]] = [
    # --- trailing markers: free, -free, less, -less ------------------------------------
    ("egg free cake", {"egg"}, False, False, ["cake"], []),
    ("eggless", {"egg"}, False, False, [], []),
    ("egg-less biryani", {"egg"}, False, False, ["biryani"], []),
    ("egg less", {"egg"}, False, False, [], []),
    ("nut-less", NUTS, False, False, [], []),
    ("nuts less", NUTS, False, False, [], []),
    ("nut free dessert", NUTS, False, False, ["dessert"], []),
    ("lactose free", {"dairy"}, False, False, [], []),
    ("tree nut free", {"tree_nut"}, False, False, [], []),
    ("gluten free pasta", {"gluten"}, False, False, ["pasta"], []),
    ("dairy free", {"dairy"}, False, False, [], []),
    ("biryani egg free", {"egg"}, False, False, ["biryani"], []),
    ("egg free, nut free", {"egg", *NUTS}, False, False, [], []),
    # "less" before a taste word asks for milder food, not for no allergen
    ("paneer less spicy", set(), False, False, ["paneer", "less", "spicy"], []),
    ("prawns less spicy", set(), False, False, ["prawns", "less", "spicy"], []),
    ("nuts less spicy", set(), False, False, ["nuts", "less", "spicy"], []),
    # ...but after a list of allergens it is the marker again
    ("egg and nut less spicy", {"egg", *NUTS}, False, False, ["spicy"], []),
    # a marker with no allergen before it is dropped silently
    ("sugar free dessert", set(), False, False, ["sugar", "dessert"], []),
    # --- allergen lists ---------------------------------------------------------------------
    ("allergic to soy", {"soy"}, False, False, [], []),
    ("chinese food, I am allergic to soy", {"soy"}, False, False, ["chinese", "am"], []),
    ("allergic to nuts and dairy", {"dairy", *NUTS}, False, False, [], []),
    ("allergic to peanuts and milk", {"peanut", "dairy"}, False, False, [], []),
    ("no egg or dairy", {"egg", "dairy"}, False, False, [], []),
    ("dairy and gluten free", {"dairy", "gluten"}, False, False, [], []),
    ("nut and egg free", {"egg", *NUTS}, False, False, [], []),
    ("allergic to egg and soy", {"egg", "soy"}, False, False, [], []),
    ("allergic to nuts, dairy and soy", {"dairy", "soy", *NUTS}, False, False, [], []),
    ("egg, dairy & gluten free", {"egg", "dairy", "gluten"}, False, False, [], []),
    ("without egg/dairy", {"egg", "dairy"}, False, False, [], []),
    ("nut egg free", {"egg", *NUTS}, False, False, [], []),
    ("no egg, dairy free", {"egg", "dairy"}, False, False, [], []),
    # --- one negation after another -----------------------------------------------------
    ("no egg and no peanuts", {"egg", "peanut"}, False, False, [], []),
    ("no egg, no dairy", {"egg", "dairy"}, False, False, [], []),
    ("no egg or no dairy", {"egg", "dairy"}, False, False, [], []),
    ("no egg & no peanuts", {"egg", "peanut"}, False, False, [], []),
    ("no egg, without dairy", {"egg", "dairy"}, False, False, [], []),
    ("allergic to egg, not dairy", {"egg", "dairy"}, False, False, [], []),
    ("no egg or allergic to dairy", {"egg", "dairy"}, False, False, [], []),
    # --- a list ends at an unjoined word ----------------------------------------------------
    ("no egg paneer biryani", {"egg"}, False, False, ["paneer", "biryani"], []),
    ("no egg prawn curry", {"egg"}, False, False, ["prawn", "curry"], []),
    ("paneer biryani without dairy", {"dairy"}, False, False, ["paneer", "biryani"], []),
    ("no egg nut free", {"egg", *NUTS}, False, False, [], []),
    # --- negated food cannot be filtered: reported, never matched -------------------------
    ("without egg, chicken", {"egg"}, False, False, [], ["without chicken"]),
    ("no egg or chicken", {"egg"}, False, False, [], ["no chicken"]),
    ("no egg or chicken biryani", {"egg"}, False, False, ["biryani"], ["no chicken"]),
    ("no chicken", set(), False, False, [], ["no chicken"]),
    ("no chicken or egg", {"egg"}, False, False, [], ["no chicken"]),
    ("without onion", set(), False, False, [], ["without onion"]),
    ("no onion paneer tikka", set(), False, False, ["paneer", "tikka"], ["no onion"]),
    ("biryani without onion", set(), False, False, ["biryani"], ["without onion"]),
    ("allergic to sesame", set(), False, False, [], ["allergic to sesame"]),
    ("allergic to egg, sesame", {"egg"}, False, False, [], ["allergic to sesame"]),
    ("without any nuts", NUTS, False, False, [], []),
    ("no", set(), False, False, [], []),
    # --- a new clause ends the list -------------------------------------------------------
    ("no peanuts, I am vegetarian", {"peanut"}, True, False, ["am"], []),
    ("no peanuts, give me a dosa", {"peanut"}, False, False, ["give", "dosa"], []),
    ("without egg, under 300", {"egg"}, False, False, ["under", "300"], []),
    ("no egg, show me paneer", {"egg"}, False, False, ["show", "paneer"], []),
    ("no egg or that peanut thing", {"egg", "peanut"}, False, False, ["thing"], []),
    # ...but not before it has an item
    ("i do not want peanuts", {"peanut"}, False, False, [], []),
    ("do not order egg", {"egg"}, False, False, [], []),
    ("no, in my food, egg", set(), False, False, ["in", "my", "egg"], []),
    # --- other ways to say no ------------------------------------------------------------
    ("i don't want any peanuts", {"peanut"}, False, False, [], []),
    ("i don\u2019t eat egg or dairy", {"egg", "dairy"}, False, False, [], []),
    ("i can't have gluten", {"gluten"}, False, False, [], []),
    ("biryani but avoid nuts", set(NUTS), False, False, ["biryani", "but"], []),
    ("curry that must not contain dairy", {"dairy"}, False, False, ["curry", "that", "must"], []),
    ("excluding egg and soy", {"egg", "soy"}, False, False, [], []),
    ("i have a peanut allergy", {"peanut"}, False, False, ["have"], []),
    ("nut and egg allergies", {"egg", *NUTS}, False, False, [], []),
    ("allergy to milk", {"dairy"}, False, False, [], []),
    ("i am gluten intolerant", {"gluten"}, False, False, ["am"], []),
    ("dosa, no meat", set(), True, False, ["dosa"], []),
    ("no meat or egg", {"egg"}, True, False, [], []),
    ("no non-veg", set(), True, False, [], []),
    # --- diet words -------------------------------------------------------------------------
    ("vegan", {"dairy", "egg"}, True, False, [], []),
    ("jain food", set(), False, True, [], []),
    ("veg only", set(), True, False, [], []),
    ("veg-only biryani", set(), True, False, ["biryani"], []),
    ("vegetarian", set(), True, False, [], []),
    ("vegetarian biryani", set(), True, False, ["biryani"], []),
    ("no egg, veg", {"egg"}, True, False, [], []),
    ("no egg, jain", {"egg"}, False, True, [], []),
    ("non vegetarian biryani", set(), False, False, ["biryani"], []),
    ("non-vegetarian biryani", set(), False, False, ["biryani"], []),
    ("non veg", set(), False, False, [], []),
    ("nonveg", set(), False, False, [], []),
    ("non-veg", set(), False, False, [], []),
    ("no egg, non veg biryani", {"egg"}, False, False, ["biryani"], []),
    # a negation right before a diet word sets no diet filter ("not veg" is not veg-only)
    ("not veg", set(), False, False, [], []),
    # --- stray joiners and markers never become food words -----------------------------------
    ("no egg and dairy free", {"egg", "dairy"}, False, False, [], []),
    ("no egg or", {"egg"}, False, False, [], []),
    ("no nut free", NUTS, False, False, [], []),
    ("dosa or idli", set(), False, False, ["dosa", "idli"], []),
    # --- plain food queries are untouched (fillers dropped) ----------------------------------
    ("egg biryani", set(), False, False, ["egg", "biryani"], []),
    ("paneer biryani", set(), False, False, ["paneer", "biryani"], []),
    ("masala dosa", set(), False, False, ["masala", "dosa"], []),
    (
        "order 10 paneer biryanis for the office",
        set(),
        False,
        False,
        ["10", "paneer", "biryanis", "office"],
        [],
    ),
    ("Spice House 7", set(), False, False, ["spice", "house", "7"], []),
    ("Pizza Palace 7", set(), False, False, ["pizza", "palace", "7"], []),
    ("something spicy under 300", set(), False, False, ["spicy", "under", "300"], []),
    ("", set(), False, False, [], []),
    # --- spellings shared with the profile's alias table ------------------------------------
    ("no crabs", {"shellfish"}, False, False, [], []),
    ("allergic to cashews and almonds", {"tree_nut"}, False, False, [], []),
    ("tree-nut free", {"tree_nut"}, False, False, [], []),
    ("allergic to soy bean", {"soy"}, False, False, [], []),
    ("allergic to shell fish", {"shellfish"}, False, False, [], []),
    ("no groundnuts", {"peanut"}, False, False, [], []),
    ("no cheese pizza", {"dairy"}, False, False, ["pizza"], []),
    ("butter chicken", set(), False, False, ["butter", "chicken"], []),
    ("no dairies", {"dairy"}, False, False, [], []),
    ("cashew nut free", {"tree_nut"}, False, False, [], []),
    # --- a dish word that is also a dairy alias is not swept into another allergen's run ------
    ("ice cream, nut free", NUTS, False, False, ["ice", "cream"], []),
    ("cheese gluten free pizza", {"gluten"}, False, False, ["cheese", "pizza"], []),
    ("garlic butter gluten free", {"gluten"}, False, False, ["garlic", "butter"], []),
    ("paneer tikka, egg free", {"egg"}, False, False, ["paneer", "tikka"], []),
    ("milk, nut free", NUTS, False, False, ["milk"], []),
    ("ghee roast gluten free", {"gluten"}, False, False, ["ghee", "roast"], []),
    # Ruling (Task 0 fix round 2): three or more comma items are a list; all are excluded.
    ("nut, cheese, gluten free", {"gluten", "dairy", *NUTS}, False, False, [], []),
    # ...but it still counts beside its own marker or negation, or with its own allergen
    ("paneer free", {"dairy"}, False, False, [], []),
    ("cheese free pizza", {"dairy"}, False, False, ["pizza"], []),
    ("cheese and butter free", {"dairy"}, False, False, [], []),
    ("cheese, dairy free", {"dairy"}, False, False, [], []),
    ("egg and cheese free", {"egg", "dairy"}, False, False, [], []),
    ("butterless naan", {"dairy"}, False, False, ["naan"], []),
    ("no paneer", {"dairy"}, False, False, [], []),
    ("no nuts or cream", {"dairy", *NUTS}, False, False, [], []),
    # ...and when a word joiner (and, or, &, /) makes it part of a list, in any order
    ("cheese and egg free", {"egg", "dairy"}, False, False, [], []),
    ("milk and nut free", {"dairy", *NUTS}, False, False, [], []),
    ("butter and egg free naan", {"egg", "dairy"}, False, False, ["naan"], []),
    ("cheese or egg free", {"egg", "dairy"}, False, False, [], []),
    ("cheese & egg free", {"egg", "dairy"}, False, False, [], []),
    ("cheese/egg free", {"egg", "dairy"}, False, False, [], []),
    ("cheese, butter and egg free", {"egg", "dairy"}, False, False, [], []),
    # fails closed: a list joined by "and" anywhere after the dish word excludes it
    ("ice cream, nut and egg free", {"egg", "dairy", *NUTS}, False, False, ["ice"], []),
    ("cheese + egg free", {"egg", "dairy"}, False, False, [], []),
    ("cheese+egg free", {"egg", "dairy"}, False, False, [], []),
    ("cheese n egg free", {"egg", "dairy"}, False, False, [], []),
    ("cheese plus egg free", {"egg", "dairy"}, False, False, [], []),
    ("milk + nut free cake", {"dairy", *NUTS}, False, False, ["cake"], []),
    # "n" and "plus" join only inside a marker run; elsewhere they stay search words
    ("mac n cheese", set(), False, False, ["mac", "n", "cheese"], []),
    ("paneer plus naan", set(), False, False, ["paneer", "plus", "naan"], []),
    ("dal + rice", set(), False, False, ["dal", "rice"], []),
    # Ruling (Task 0 fix round 2): three or more comma items are an allergen list
    ("cheese, butter, egg free", {"egg", "dairy"}, False, False, [], []),
    ("milk, cheese, nut free", {"dairy", *NUTS}, False, False, [], []),
    # Ruling (Task 0 fix round 2): one comma or pure adjacency keeps the food-word reading,
    # as the required rows "ice cream, nut free" and "garlic butter gluten free" need
    ("cheese, egg free", {"egg"}, False, False, ["cheese"], []),
    ("cheese egg free", {"egg"}, False, False, ["cheese"], []),
    # --- a negated list joins on the run joiners ("n", "plus") and on "nor" too -------------
    # Each once left "nuts" as a search word with only egg excluded (a fail-open).
    ("no egg n nuts", {"egg", *NUTS}, False, False, [], []),
    ("no egg plus nuts", {"egg", *NUTS}, False, False, [], []),
    ("without egg plus nuts", {"egg", *NUTS}, False, False, [], []),
    ("allergic to egg n nuts", {"egg", *NUTS}, False, False, [], []),
    ("no egg nor nuts", {"egg", *NUTS}, False, False, [], []),
    ("neither egg nor nuts", {"egg", *NUTS}, False, False, [], []),
    ("allergic to egg plus soy n dairy", {"egg", "soy", "dairy"}, False, False, [], []),
    ("no egg n", {"egg"}, False, False, [], []),
    # fails closed: a word joined to a negated list is negated, never searched for
    ("no egg plus naan", {"egg"}, False, False, [], ["no naan"]),
]

# Hinglish phrasings, read the way search reads them: normalised first, then parsed.
HINGLISH_CORPUS: list[tuple[str, set[str], bool, bool, list[str], list[str]]] = [
    ("bina anda", {"egg"}, False, False, [], []),
    ("bina anda biryani", {"egg"}, False, False, ["biryani"], []),
    ("anda ke bina biryani", {"egg"}, False, False, ["biryani"], []),
    ("anda nahi chahiye", {"egg"}, False, False, [], []),
    ("mujhe biryani chahiye, anda nahi", {"egg"}, False, False, ["biryani"], []),
    ("bina anda aur jhinga", {"egg", "shellfish"}, False, False, [], []),
    ("bina anda n nuts", {"egg", *NUTS}, False, False, [], []),
    ("anda ya dahi ke bina", {"egg", "dairy"}, False, False, [], []),
    ("jhinga se allergy hai", {"shellfish"}, False, False, [], []),
    # "allergy to X" reads as "allergic to X", never "allergic to to X"
    ("allergy to peanut", {"peanut"}, False, False, [], []),
    ("allergy to egg and nuts", {"egg", *NUTS}, False, False, [], []),
    ("biryani, allergy to egg", {"egg"}, False, False, ["biryani"], []),
    ("mujhe moongphali se allergy hai, kuch meetha do", {"peanut"}, False, False, ["dessert"], []),
    ("bina chicken biryani", set(), False, False, ["biryani"], ["without chicken"]),
    ("chicken nahi", set(), False, False, [], ["no chicken"]),
    ("kuch teekha veg khana 300 ke andar", set(), True, False, ["spicy", "300"], []),
    ("kam teekha paneer", set(), False, False, ["less", "spicy", "paneer"], []),
    ("shakahari thali", set(), True, False, ["thali"], []),
    ("ek chicken biryani mangwa do", set(), False, False, ["chicken", "biryani"], []),
    ("chiken biriyani", set(), False, False, ["chicken", "biryani"], []),
    ("jhinga kari", set(), False, False, ["prawn", "curry"], []),
    ("anda free biryani", {"egg"}, False, False, ["biryani"], []),
    ("panner tikka bina anda", {"egg"}, False, False, ["paneer", "tikka"], []),
    # Fix round 1, I1: a leading negation covers every adjacent allergen, like a trailing one
    ("bina anda jhinga", {"egg", "shellfish"}, False, False, [], []),
    ("bina jhinga anda biryani", {"egg", "shellfish"}, False, False, ["biryani"], []),
    ("bina anda kaju", {"egg", "tree_nut"}, False, False, [], []),
    ("bina kaju badam", {"tree_nut"}, False, False, [], []),
    ("bina tree nut anda", {"tree_nut", "egg"}, False, False, [], []),
    ("nahi anda jhinga", {"egg", "shellfish"}, False, False, [], []),
    ("bina anda aur jhinga kaju", {"egg", "shellfish", "tree_nut"}, False, False, [], []),
    # Fix round 1, M1: more negation spellings, and "lekin", "par", "magar" end a clause
    ("anda nhi", {"egg"}, False, False, [], []),
    ("anda nai", {"egg"}, False, False, [], []),
    ("anda na", {"egg"}, False, False, [], []),
    # ...but "na" is also a tag particle ("please", "right?"): a negation only right after an
    # allergen word or before a clause-end verb, filler anywhere else
    ("dal makhani na yaar", set(), False, False, ["dal", "makhani"], []),
    ("paneer tikka na", set(), False, False, ["paneer", "tikka"], []),
    ("kuch spicy batao na", set(), False, False, ["spicy"], []),
    ("anda na dalna", {"egg"}, False, False, [], []),
    ("jhinga na", {"shellfish"}, False, False, [], []),
    ("tree nut na", {"tree_nut"}, False, False, [], []),
    ("biryani mangwa do na", set(), False, False, ["biryani"], []),
    ("chicken na dalna", set(), False, False, [], ["no chicken"]),
    ("jhinga mat", {"shellfish"}, False, False, [], []),
    ("anda mat dalna", {"egg"}, False, False, [], []),
    ("anda nahi chahiye lekin biryani do", {"egg"}, False, False, ["biryani"], []),
    ("biryani do par anda nahi", {"egg"}, False, False, ["biryani"], []),
    ("biryani magar jhinga mat", {"shellfish"}, False, False, ["biryani"], []),
]


@pytest.mark.parametrize(
    ("query", "exclude", "veg_only", "jain_only", "words", "not_applied"),
    CORPUS,
    ids=[row[0] or "<empty>" for row in CORPUS],
)
def test_corpus(
    query: str,
    exclude: set[str],
    veg_only: bool,
    jain_only: bool,
    words: list[str],
    not_applied: list[str],
):
    parsed = parse_query_diet(query)
    assert set(parsed.exclude) == exclude
    assert (parsed.veg_only, parsed.jain_only) == (veg_only, jain_only)
    assert list(parsed.words) == words
    assert list(parsed.not_applied) == not_applied


@pytest.mark.parametrize(
    ("query", "exclude", "veg_only", "jain_only", "words", "not_applied"),
    HINGLISH_CORPUS,
    ids=[row[0] for row in HINGLISH_CORPUS],
)
def test_hinglish_corpus(
    query: str,
    exclude: set[str],
    veg_only: bool,
    jain_only: bool,
    words: list[str],
    not_applied: list[str],
):
    parsed = parse_query_diet(normalize_query(query))
    assert set(parsed.exclude) == exclude
    assert (parsed.veg_only, parsed.jain_only) == (veg_only, jain_only)
    assert list(parsed.words) == words
    assert list(parsed.not_applied) == not_applied


def test_none_is_an_empty_query():
    assert parse_query_diet(None) == parse_query_diet("")


def test_exclusions_are_sorted_and_unique():
    assert parse_query_diet("no nuts, no peanuts, vegan").exclude == (
        "dairy",
        "egg",
        "peanut",
        "tree_nut",
    )


def test_corpus_queries_are_unique():
    queries = [row[0] for row in CORPUS]
    assert len(queries) == len(set(queries))
    hinglish = [row[0] for row in HINGLISH_CORPUS]
    assert len(hinglish) == len(set(hinglish))
