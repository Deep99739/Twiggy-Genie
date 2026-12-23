"""Hinglish and misspelt food words, rewritten to the dataset's spelling before search.

The rewrite feeds the diet parser, so it must never turn an exclusion into a search word
and never drop a negation; for plain English it must change nothing the parser reads.
"""

import json
import re
from pathlib import Path

import pytest

from tests.unit.core.test_query_diet_corpus import CORPUS
from twiggy.core.lexicon import FILLER, FOOD_SYNONYMS, normalize_query
from twiggy.core.policy import allergen_tags
from twiggy.core.query_diet import parse_query_diet

DATASET = Path(__file__).resolve().parents[3] / "twiggy_genie_v1_Dataset"


def test_normalize_query():
    assert normalize_query("Chiken Biriyani") == "chicken biryani"
    assert normalize_query("mujhe ek panner dosai chahiye") == "paneer dosa"
    assert normalize_query("mysore masala dosa") == "mysore masala dosa"


def test_the_required_synonyms():
    required = {
        **dict.fromkeys(("biriyani", "briyani", "biryanee"), "biryani"),
        **dict.fromkeys(("panner", "paner"), "paneer"),
        **dict.fromkeys(("dosai", "dosha"), "dosa"),
        **dict.fromkeys(("chiken", "murgh", "murg"), "chicken"),
        "jhinga": "prawn",
        "anda": "egg",
        "machli": "fish",
        "chawal": "rice",
        **dict.fromkeys(("meetha", "mithai"), "dessert"),
        **dict.fromkeys(("roti", "chapati"), "roti"),
        "kari": "curry",
    }
    for word, target in required.items():
        assert FOOD_SYNONYMS[word] == target, word
        assert normalize_query(word) == target, word


def test_the_required_fillers():
    required = {"mujhe", "chahiye", "do", "dena", "ek", "please", "wala", "wali", "kuch", "khana"}
    assert required <= FILLER
    for word in required:
        assert normalize_query(f"{word} biryani") == "biryani", word


def test_do_is_dropped_so_it_cannot_match_dosa():
    # "do" is a prefix of "dosa": left in, "biryani mangwa do" would also look for dosa.
    assert normalize_query("ek chicken biryani mangwa do") == "chicken biryani"
    assert normalize_query("do paneer biryani dena") == "paneer biryani"


def test_synonyms_never_map_to_a_filler_or_a_parser_keyword():
    keywords = {"no", "not", "without", "allergic", "free", "less", "and", "or", "n", "plus"}
    for word, target in FOOD_SYNONYMS.items():
        assert target not in FILLER and target not in keywords, word
        assert word not in FILLER, word


def test_synonym_targets_are_dataset_words_where_the_dataset_has_them():
    """Every target is a word of some dish name or cuisine, except the known gaps."""
    dishes = json.loads((DATASET / "dishes.json").read_text())
    restaurants = json.loads((DATASET / "restaurants.json").read_text())
    text = " ".join(d["name"] for d in dishes) + " " + " ".join(r["cuisine"] for r in restaurants)
    words = set(text.lower().replace("(", " ").replace(")", " ").split())
    # The dataset has no roti or chapati; "roti" is kept as the brief's spelling.
    gaps = {"roti"}
    allergen_only = {"crab", "curd", "milk", "butter", "peanut", "almond", "cashew", "wheat"}
    for target in set(FOOD_SYNONYMS.values()) - gaps - allergen_only:
        assert any(w.startswith(target) for w in words), target


# --- punctuation and English are left as the parser reads them ----------------------------


def test_punctuation_tokens_are_kept():
    assert normalize_query("no egg, dairy free") == "no egg , dairy free"
    assert normalize_query("cheese+egg free") == "cheese + egg free"
    assert normalize_query("without egg/dairy") == "without egg / dairy"


@pytest.mark.parametrize(
    "query", [row[0] for row in CORPUS], ids=[row[0] or "<empty>" for row in CORPUS]
)
def test_english_corpus_parses_the_same_after_normalising(query: str):
    assert parse_query_diet(normalize_query(query)) == parse_query_diet(query)


# --- negations survive and never become search words ---------------------------------------


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("bina anda", "without egg"),
        ("bina anda biryani", "without egg biryani"),
        # A trailing negation ("anda nahi", "anda ke bina") moves to the end, in front of the
        # list it negates, so it cannot swallow the words after it.
        ("anda ke bina biryani", "biryani without egg"),
        ("biryani anda ke bina", "biryani without egg"),
        ("anda nahi chahiye", "no egg"),
        ("mujhe biryani chahiye, anda nahi", "biryani , no egg"),
        ("mujhe anda nahi chahiye, biryani do", "biryani no egg"),
        ("anda aur jhinga ke bina", "without egg and prawn"),
        ("anda ya paneer nahi", "no egg or paneer"),
        ("jhinga se allergy hai", "allergic to prawn"),
        ("mujhe tree nut se allergic hoon", "allergic to tree nut"),
        ("peanut allergy", "allergic to peanut"),
        ("allergy to peanut", "allergic to peanut"),
        ("allergy to egg and nuts", "allergic to egg and nuts"),
        ("allergies to milk", "allergic to milk"),
        ("chicken anda nahi", "chicken no egg"),
        ("anda bina", "without egg"),
        # Fails closed: joined or adjacent allergens all go into the negated list...
        ("anda jhinga nahi", "no egg , prawn"),
        ("anda biryani nahi", "no egg , biryani"),
        ("anda, jhinga nahi", "no egg , prawn"),
        ("biryani aur anda nahi", "no biryani and egg"),
        # ...but a comma joins only allergens, so the dish before it is still searched
        ("biryani, anda nahi", "biryani , no egg"),
        ("biryani, anda aur nuts nahi", "biryani , no egg and nuts"),
        # ...and a negation with nothing before it negates what follows
        ("nahi anda", "no egg"),
        # A leading Hinglish negation joins adjacent allergens with commas too (I1)...
        ("bina anda jhinga", "without egg + prawn"),
        ("bina jhinga anda biryani", "without prawn + egg biryani"),
        ("bina kaju badam", "without cashew + almond"),
        ("bina tree nut anda", "without tree nut + egg"),
        ("nahi anda jhinga", "no egg + prawn"),
        ("bina anda aur jhinga kaju", "without egg and prawn + cashew"),
        # ...but an English leading negation is left exactly as the parser reads it
        ("no egg prawn curry", "no egg prawn curry"),
        ("without egg peanut", "without egg peanut"),
        # More negation spellings, and clause words a negation never reaches past (M1)
        ("anda nhi", "no egg"),
        ("anda nai", "no egg"),
        ("anda na", "no egg"),
        ("jhinga mat", "no prawn"),
        ("anda mat dalna", "no egg"),
        ("anda nahi chahiye lekin biryani do", "biryani no egg"),
        ("biryani magar jhinga mat", "biryani no prawn"),
        ("biryani par anda nahi", "biryani no egg"),
        ("kam teekha paneer", "less spicy paneer"),
        ("teekha veg khana", "spicy veg"),
        ("shakahari biryani", "vegetarian biryani"),
    ],
)
def test_negations_are_kept_in_front_of_what_they_negate(query: str, expected: str):
    assert normalize_query(query) == expected


@pytest.mark.parametrize(
    ("query", "exclude", "words"),
    [
        ("bina anda", {"egg"}, []),
        ("bina anda biryani", {"egg"}, ["biryani"]),
        ("anda ke bina biryani", {"egg"}, ["biryani"]),
        ("biryani anda ke bina", {"egg"}, ["biryani"]),
        ("anda nahi chahiye", {"egg"}, []),
        ("mujhe biryani chahiye, anda nahi", {"egg"}, ["biryani"]),
        ("anda aur jhinga ke bina", {"egg", "shellfish"}, []),
        ("anda jhinga nahi", {"egg", "shellfish"}, []),
        ("anda, jhinga nahi", {"egg", "shellfish"}, []),
        ("chicken anda jhinga nahi", {"egg", "shellfish"}, ["chicken"]),
        ("jhinga se allergy hai", {"shellfish"}, []),
        ("bina dahi", {"dairy"}, []),
        ("bina makhan", {"dairy"}, []),
        ("bina kaju ya badam", {"tree_nut"}, []),
        ("moongphali nahi", {"peanut"}, []),
        ("anda free biryani", {"egg"}, ["biryani"]),
        ("nahi anda", {"egg"}, []),
        ("bina anda n nuts", {"egg", "peanut", "tree_nut"}, []),
    ],
)
def test_hinglish_exclusions_never_become_search_words(
    query: str, exclude: set[str], words: list[str]
):
    parsed = parse_query_diet(normalize_query(query))
    assert set(parsed.exclude) == exclude
    assert list(parsed.words) == words
    assert all(allergen_tags(w) is None for w in parsed.words), parsed


def test_ek_aur_does_not_reach_search():
    assert parse_query_diet(normalize_query("ek aur")).words == ()


def test_no_dataset_word_is_rewritten_or_dropped():
    """Every word of every dish name, restaurant name and cuisine normalises to itself, so
    Hinglish fillers and negations ("na", "par", "mat") can never break a real search."""
    dishes = json.loads((DATASET / "dishes.json").read_text())
    restaurants = json.loads((DATASET / "restaurants.json").read_text())
    text = [d["name"] for d in dishes] + [r["name"] + " " + r["cuisine"] for r in restaurants]
    words = {w for t in text for w in re.findall(r"[a-z0-9]+", t.lower())}
    assert len(words) > 100
    for word in sorted(words):
        assert normalize_query(word) == word, word
    for name in sorted({d["name"] for d in dishes}):
        assert normalize_query(name) == " ".join(re.findall(r"[a-z0-9]+", name.lower())), name
