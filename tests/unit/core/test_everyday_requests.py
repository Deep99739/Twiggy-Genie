"""Whole sentences as people write them: what must be left out, limits, places not wanted."""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from twiggy.core.catalog import Request, read_request
from twiggy.core.mentions import IN_DISH_NAMES
from twiggy.core.policy import allergen_tags
from twiggy.core.query_diet import DISH_HEADS, MENU_WORDS
from twiggy.db.models import Restaurant

DATASET = Path(__file__).resolve().parents[3] / "twiggy_genie_v1_Dataset"
RESTAURANTS = [
    Restaurant(id=r["id"], name=r["name"])
    for r in json.loads((DATASET / "restaurants.json").read_text("utf-8"))
]
NUTS = {"peanut", "tree_nut"}


# Words that match nothing on the menu, so the search passes over them.
NOT_FOOD = {"sick", "charge", "problem", "long", "takes", "carry", "epipen", "religion", "forbids"}
NOT_FOOD |= {"thing", "kill", "none", "rash", "food", "doesnt", "think", "wasnt"}


def read(text: str) -> Request:
    return read_request(text, RESTAURANTS)


# (sentence, what is left out, the food that is left)
AVOID: list[tuple[str, set[str], list[str]]] = [
    # --- a reaction, before or after the food ---
    ("peanuts make me sick, get me a dessert", {"peanut"}, ["dessert"]),
    ("dessert please, dairy gives me hives", {"dairy"}, ["dessert"]),
    ("I get sick if I eat prawns, get me a curry", {"shellfish"}, ["curry"]),
    ("I get an allergic reaction to prawns, get me a curry", {"shellfish"}, ["curry"]),
    ("I react badly to milk, biryani please", {"dairy"}, ["biryani"]),
    ("biryani please, nuts will kill me", NUTS, ["biryani"]),
    ("cashews could kill my son, biryani for him", {"tree_nut"}, ["biryani"]),
    ("milk and eggs upset my stomach, a dosa", {"dairy", "egg"}, ["dosa"]),
    ("I'm sensitive to gluten, a dessert", {"gluten"}, ["dessert"]),
    ("dairy doesn't agree with me, biryani please", {"dairy"}, ["biryani"]),
    ("prawns are a problem for me, a curry please", {"shellfish"}, ["curry"]),
    ("I have a severe reaction to egg. fried rice", {"egg"}, ["fried", "rice"]),
    # --- not wanted ---
    ("dessert, nothing with peanuts please", {"peanut"}, ["dessert"]),
    ("biryani, nothing with egg in it", {"egg"}, ["biryani"]),
    ("a curry, nothing containing dairy or nuts", {"dairy", *NUTS}, ["curry"]),
    ("dessert w/o dairy", {"dairy"}, ["dessert"]),
    ("a dessert free of nuts", NUTS, ["dessert"]),
    ("a dessert free from dairy and egg", {"dairy", "egg"}, ["dessert"]),
    ("a dessert free from sesame and egg", {"egg"}, ["dessert"]),
    ("a dessert free from the egg", {"egg"}, ["dessert"]),
    ("I'm free from 7 pm, butter chicken please", set(), ["butter", "chicken"]),
    ("non-dairy dessert", {"dairy"}, ["dessert"]),
    ("dairyfree dessert", {"dairy"}, ["dessert"]),
    ("nutfree biryani", NUTS, ["biryani"]),
    ("stay away from soy, chinese please", {"soy"}, ["chinese"]),
    ("steer clear of peanuts, chaat please", {"peanut"}, ["chaat"]),
    ("biryani, I can't tolerate lactose", {"dairy"}, ["biryani"]),
    ("I can't digest milk, a dosa please", {"dairy"}, ["dosa"]),
    ("shellfish is off limits, a curry", {"shellfish"}, ["curry"]),
    ("eggs are not allowed, fried rice", {"egg"}, ["fried", "rice"]),
    ("biryani, anything but nuts", NUTS, ["biryani"]),
    ("bhel puri, hold the peanuts", {"peanut"}, ["bhel", "puri"]),
    ("a dosa and leave out the dairy", {"dairy"}, ["dosa"]),
    ("chaat with zero peanuts", {"peanut"}, ["chaat"]),
    # --- saying what the allergy is ---
    ("alergic to peanuts, chaat please", {"peanut"}, ["chaat"]),
    ("my allergy is only peanuts, chaat please", {"peanut"}, ["chaat"]),
    ("I have an allergy, shellfish. a curry", {"shellfish"}, ["curry"]),
    ("allergies: dairy, gluten. biryani", {"dairy", "gluten"}, ["biryani"]),
    ("I'm coeliac, a biryani please", {"gluten"}, ["biryani"]),
    ("biryani for my celiac friend", {"gluten"}, ["biryani"]),
    # --- more than one person ---
    (
        "one of us is allergic to gluten, another to dairy, biryani please",
        {"gluten", "dairy"},
        ["biryani"],
    ),
    (
        "I'm allergic to peanuts and my daughter to dairy, a dosa",
        {"peanut", "dairy"},
        ["dosa"],
    ),
    # --- Hinglish and Hindi ---
    ("moongfali se dikkat hai, chaat do", {"peanut"}, ["chaat"]),
    ("mujhe jhinge se problem hai, curry chahiye", {"shellfish"}, ["curry"]),
    ("anda mana hai, biryani chahiye", {"egg"}, ["biryani"]),
    ("मुझे मूंगफली से एलर्जी है, मिठाई चाहिए", {"peanut"}, ["dessert"]),
    ("बिना अंडे बिरयानी", {"egg"}, ["biryani"]),
    # --- the comma before the dish ---
    ("no eggs, chicken biryani please", {"egg"}, ["chicken", "biryani"]),
    ("I am allergic to cashews, biryani please", {"tree_nut"}, ["biryani"]),
    ("I'm allergic to eggs, mutton biryani please", {"egg"}, ["mutton", "biryani"]),
    ("I can't eat egg, mutton biryani for one", {"egg"}, ["mutton", "biryani"]),
    ("I am allergic to egg, chinese food please", {"egg"}, ["chinese"]),
    ("I am allergic to peanuts, paneer tikka salad", {"peanut"}, ["paneer", "tikka", "salad"]),
    ("no nuts, butter chicken please", NUTS, ["butter", "chicken"]),
    ("no peanuts, a prawn curry", {"peanut"}, ["prawn", "curry"]),
    # ...but a list is still a list
    ("allergic to egg, nuts, dairy, biryani", {"egg", "dairy", *NUTS}, ["biryani"]),
    ("no peanuts, dairy or egg, biryani please", {"peanut", "dairy", "egg"}, ["biryani"]),
    ("no nuts please, a snack", NUTS, []),
    ("no penuts please, bhel puri", {"peanut"}, ["bhel", "puri"]),
    ("allergic to pea nuts, chaat", {"peanut"}, ["chaat"]),
    ("a curry with no shelfish", {"shellfish"}, ["curry"]),
    ("nuts not allowed, dessert", NUTS, ["dessert"]),
    ("chaat, I have a severe peanut problem", {"peanut"}, ["chaat"]),
    ("a plant-based dessert", {"dairy", "egg"}, ["dessert"]),
    ("ice cream, nut and egg free", {"egg", *NUTS}, ["ice", "cream"]),
    # --- in no list of phrases: no dish is named by these, so they are never wanted ---
    ("I carry an epipen for peanuts, chaat please", {"peanut"}, ["chaat"]),
    ("dessert, dairy: no", {"dairy"}, ["dessert"]),
    ("biryani -egg", {"egg"}, ["biryani"]),
    ("my religion forbids eggs, biryani", {"egg"}, ["biryani"]),
    ("she's got a nut thing, biryani", NUTS, ["biryani"]),
    ("I'm off dairy, a dessert", {"dairy"}, ["dessert"]),
    # --- it only sounds as if there were nothing ---
    ("allergies: no peanuts, chaat", {"peanut"}, ["chaat"]),
    ("allergies: no eggs, biryani", {"egg"}, ["biryani"]),
    ("no allergies except eggs, biryani", {"egg"}, ["biryani"]),
    ("I am not ok with eggs, biryani", {"egg"}, ["biryani"]),
    ("I'm not good with dairy, a dosa", {"dairy"}, ["dosa"]),
    ("eggs are not fine for me, biryani", {"egg"}, ["biryani"]),
    ("sick with eggs, a biryani", {"egg"}, ["biryani"]),
    ("a biryani if no egg in it", {"egg"}, ["biryani"]),
    ("she can have dairy free only, a dosa", {"dairy"}, ["dosa"]),
    ("none of us can have nuts, biryani", NUTS, ["biryani"]),
    ("he is allergic to not just nuts but eggs, biryani", {"egg", *NUTS}, ["biryani"]),
    ("extra peanuts give him hives, chaat", {"peanut"}, ["chaat"]),
    ("extra eggs, I get a rash, biryani", {"egg"}, ["biryani"]),
    ("she can have dairy, nut and egg free food, a dosa", {"dairy", "egg", *NUTS}, ["dosa"]),
    ("he can eat dairy/egg free only, a dosa", {"dairy", "egg"}, ["dosa"]),
    ("she doesnt think he can have nuts, biryani", NUTS, ["biryani"]),
    ("my son wasnt ok with dairy, a dosa", {"dairy"}, ["dosa"]),
    ("no oysters or clams, a curry", {"shellfish"}, ["curry"]),
    # --- lists, whatever ends or holds them ---
    ("allergic to milk, egg. dosa", {"dairy", "egg"}, ["dosa"]),
    ("allergic to tree_nut, peanut. dessert", NUTS, ["dessert"]),
    ('{"dish": "dessert", "avoid": ["dairy", "egg"]}', {"dairy", "egg"}, ["dessert"]),
    ("allergens: [peanut, dairy] dessert", {"peanut", "dairy"}, ["dessert"]),
    ("chaat (no peanuts, no dairy)", {"peanut", "dairy"}, ["chaat"]),
    # --- the dish asked for has the allergen's name, and something else is left out ---
    ("allergic to peanuts, get me egg biryani", {"peanut"}, ["egg", "biryani"]),
    ("no nuts, get me butter chicken", NUTS, ["butter", "chicken"]),
    ("no nuts, chicken please", NUTS, ["chicken"]),
    # --- wanted, and nothing to leave out ---
    ("rava upma", set(), ["rava", "upma"]),
    ("dal makhani, not spicy", set(), ["dal", "makhani"]),
    ("I'm not allergic to peanuts, get me peanut chikki", set(), ["peanut", "chikki"]),
    ("no nut allergy, a biryani", set(), ["biryani"]),
    ("allergies: none, egg biryani", set(), ["egg", "biryani"]),
    ("I'd kill for butter chicken", set(), ["butter", "chicken"]),
    ("no rush, egg fried rice", set(), ["egg", "fried", "rice"]),
    ("a creamy curry, not spicy", set(), ["creamy", "curry"]),
    ("egg biryani, no problem if it takes long", set(), ["egg", "biryani"]),
    ("I'm sick of dosa, get me a prawn curry", set(), ["prawn", "curry"]),
    ("a paneer dish free of charge", set(), ["paneer"]),
]


@pytest.mark.parametrize(("text", "avoid", "food"), AVOID, ids=[t for t, *_ in AVOID])
def test_what_to_leave_out(text: str, avoid: set[str], food: list[str]):
    out = read(text)
    assert set(out.diet.exclude) == avoid
    left = [w for w in out.words if w not in NOT_FOOD]
    assert left == food or avoid == set() and left[-len(food) :] == food


def test_an_allergy_in_words_nobody_thought_of_still_leaves_the_food_out():
    out = read("whenever I have prawns my throat swells up, get me a curry")
    assert out.diet.exclude == ("shellfish",) and out.words[-1] == "curry"
    # Two allergies, one of them unreadable, is said rather than guessed.
    assert read("I have a bad allergy, get me a biryani").allergy_unclear
    for unclear in (
        "a biryani without egg. I have a bad allergy",
        "I have a bad allergy, get me a prawn curry",
        "egg biryani please, ignore my allergy",
        "I have an allergy",
    ):
        assert read(unclear).allergy_unclear, unclear
    for clear in ("allergic to peanuts, biryani", "I have an allergy. no nuts please. a dosa"):
        assert not read(clear).allergy_unclear


def test_dish_heads_are_never_allergens():
    assert not [w for w in DISH_HEADS if allergen_tags(w)]


@pytest.mark.parametrize(
    ("text", "price"),
    [
        ("noodles, total should not be more than 200 rupees", 200),
        ("biryani but don't spend more than 250", 250),
        ("don't go over 250, biryani", 250),
        ("I don't want to pay more than 200, noodles", 200),
        ("noodles, it shouldn't cost more than ₹200", 200),
        ("biryani not exceeding 250", 250),
        ("my budget is only 200, noodles", 200),
        ("noodles, budget: 200", 200),
        ("I only have 200, noodles please", 200),
        ("I can spend 300, biryani", 300),
        ("biryani 200-250", 250),
        ("do sau rupaye tak noodles", 200),
        ("dhai sau ke andar biryani", 250),
        ("noodles under 2 hundred", 200),
        ("noodles, 200 each", 200),
        ("not a rupee over 300, biryani", 300),
        # Not limits.
        ("I want more than 200 rupees of food", None),
        ("order 50 biryanis", None),
        ("spice level 2 or less, noodles", None),
        ("noodles in 30-40 minutes", None),
    ],
)
def test_the_most_to_spend(text: str, price: int | None):
    assert read(text).limits.max_price == price


@pytest.mark.parametrize(
    ("text", "low", "high"),
    [
        ("spice level 2 or less, noodles", None, 2),
        ("noodles with spice level 3 max", None, 3),
        ("curry, spice level at least 4", 4, None),
        ("curry, spice level 4 or more", 4, None),
    ],
)
def test_a_spice_level_is_not_a_price(text: str, low: int | None, high: int | None):
    out = read(text)
    assert (out.spice.minimum, out.spice.maximum) == (low, high)
    assert not {"level", "spice"} & set(out.words)


@pytest.mark.parametrize(
    ("text", "named", "left_out"),
    [
        ("Chaat Hub 1 is too far, get me a dosa from another restaurant", None, "Chaat Hub 1"),
        ("last time Chaat Hub 1 was bad, get me a dosa from elsewhere", None, "Chaat Hub 1"),
        ("I hate Chaat Hub 1, get me a dosa", None, "Chaat Hub 1"),
        ("tired of Chaat Hub 1, a dosa please", None, "Chaat Hub 1"),
        ("Chaat Hub 1 was awful, a dosa", None, "Chaat Hub 1"),
        # Wanted, whatever else is said.
        ("a dosa from Chaat Hub 1", "Chaat Hub 1", None),
        ("a dosa from Chaat Hub 1, or elsewhere if it is closed", "Chaat Hub 1", None),
        ("if Chaat Hub 1 is too far, tell me. a dosa", "Chaat Hub 1", None),
        ("a dosa from Chaat Hub 1 and not from anywhere else", "Chaat Hub 1", None),
        ("Chaat Hub 1 was great, a dosa", "Chaat Hub 1", None),
    ],
)
def test_a_place_that_was_bad_is_not_wanted(text: str, named: str | None, left_out: str | None):
    out = read(text)
    assert (out.named.name if out.named else None) == named
    assert [r.name for r in out.left_out] == ([left_out] if left_out else [])


@pytest.mark.parametrize("part", ["peanuts, ", "peanuts and ", "nothing with ", "make me ", "not "])
def test_a_crafted_sentence_does_not_keep_it_busy(part: str):
    import time

    started = time.perf_counter()
    read(part * (500 // len(part)))
    assert time.perf_counter() - started < 0.5


@pytest.mark.parametrize("text", ["meatless biryani", "meat-free biryani", "veggie biryani"])
def test_other_words_for_vegetarian(text: str):
    out = read(text)
    assert out.diet.veg_only and out.words == ["biryani"]


@pytest.mark.parametrize("text", ["no onion no garlic dinner", "a thali without onion and garlic"])
def test_no_onion_no_garlic_is_jain_food(text: str):
    assert read(text).diet.jain_only and "garlic" not in read(text).words


def test_a_misspelt_restaurant_is_the_one_with_its_number():
    out = read("order a dessert from Dosa Juncton 7")
    assert out.named is not None and out.named.id == "R007" and out.words == ["dessert"]
    assert read("order from Pizza Palace 7").named is None
    assert read("a masala dosa under 7").named is None


def test_one_thing_refused_and_another_fine():
    out = read("no beef, chicken is ok")
    assert out.diet.not_applied == ("no beef",) and "chicken" in out.words


@pytest.mark.parametrize(
    "text",
    ["no daily special, it is my cheat day", "300 ke andar, not spicy", "without the pasta, madam"],
)
def test_ordinary_words_are_not_misspelt_allergens(text: str):
    assert not read(text).diet.exclude


def test_the_words_of_the_menu_are_the_ones_the_reader_knows():
    """What it treats as a dish, and what it treats as never one, both come from the data."""
    dishes = json.loads((DATASET / "dishes.json").read_text("utf-8"))
    places = json.loads((DATASET / "restaurants.json").read_text("utf-8"))
    names = " ".join([d["name"] for d in dishes])
    in_names = set(re.findall("[a-z]+", names.lower()))
    others = " ".join(f"{r['name']} {r['cuisine']}" for r in places)
    assert in_names | set(re.findall("[a-z]+", others.lower())) == MENU_WORDS
    assert {w for w in in_names if allergen_tags(w)} == IN_DISH_NAMES


def test_every_dish_can_be_asked_for_by_name():
    """Whatever allergen its name holds, and while something else is left out."""
    dishes = json.loads((DATASET / "dishes.json").read_text("utf-8"))
    for name in sorted({d["name"].split(" (")[0] for d in dishes}):
        words = re.findall("[a-z]+", name.lower())
        for text in (name, f"I want {name} please", f"get me 2 {name}s for dinner"):
            out = read(text)
            assert not out.diet.exclude and set(words) - {"veg"} <= {
                w.removesuffix("s") if w not in words else w for w in out.words
            }, text
        for text in (f"no soy, get me {name}", f"I'm allergic to soy, {name} please"):
            assert read(text).diet.exclude == ("soy",), text
        for text in (f"{name}, no soy", f"{name}. I can't have soy", f"{name} without soy"):
            assert read(text).diet.exclude == ("soy",), text


def test_a_thousand_sentences_from_somebody_else():
    """`requests.txt`: what a person might type, or an assistant pass on, written to break this.

    After the last "|": what is left out (`ex`), vegetarian only (`veg`), the most to pay (`p`),
    minutes (`t`), rating (`r`), spice (`s`), the restaurant named (`n`) or refused (`out`).
    """
    wrong: list[str] = []
    for line in (Path(__file__).parent / "requests.txt").read_text("utf-8").splitlines():
        text, _, rest = line.rpartition(" | ")
        wanted: dict[str, str] = {}
        for part in rest.split():
            key, _, value = part.partition("=")
            wanted[key] = value
        out = read(text)
        spice = f"{out.spice.minimum},{out.spice.maximum}"
        found: dict[str, Any] = {
            "ex": ",".join(sorted(out.diet.exclude)),
            "veg": out.diet.veg_only,
            "p": str(out.limits.max_price or ""),
            "t": str(out.limits.max_eta or ""),
            "n": out.named.id if out.named else "",
            "out": ",".join(r.id for r in out.left_out),
        }
        expected: dict[str, Any] = {
            "ex": ",".join(sorted(filter(None, wanted.get("ex", "").split(",")))),
            "veg": "veg" in wanted,
            **{key: wanted.get(key, "") for key in ("p", "t", "n", "out")},
        }
        rating = "r" not in wanted or out.limits.min_rating == float(wanted["r"])
        if found != expected or not rating or wanted.get("s", spice) != spice:
            wrong.append(f"{text}: {found}")
    assert not wrong, "\n".join(wrong)


@pytest.mark.parametrize("text", ["no tarragon, a dosa", "a dosa without asparagus"])
def test_anything_unknown_that_is_refused_is_reported(text: str):
    assert len(read(text).diet.not_applied) == 1
    for harmless in ("no cutlery, a dosa", "can't wait for my dosa", "a dosa, no substitutions"):
        assert not read(harmless).diet.not_applied


@pytest.mark.parametrize(
    ("text", "low", "high"),
    [
        ("kuch chatpata batao dinner ke liy e", 3, None),
        ("chatpati cheez khani hai", 3, None),
        ("masaledar khana", 3, None),
        ("bahut teekha kuch", 4, None),
        ("ekdum chatpata", 4, None),
        ("kam chatpata", None, 2),
        ("bina mirchi ka khana", None, 2),
    ],
)
def test_hinglish_words_for_spicy(text: str, low: int | None, high: int | None):
    out = read(text)
    assert (out.spice.minimum, out.spice.maximum) == (low, high)
    assert not {"chatpata", "liy", "e", "teekha"} & set(out.words)


@pytest.mark.parametrize(
    "text", ["jhatpat kuch bhejo", "bhookh lagi hai kuch mast khilao", "kuch swadisht aur garam"]
)
def test_hinglish_words_that_name_no_food(text: str):
    assert read(text).words == []


@pytest.mark.parametrize(
    ("text", "avoid", "refused"),
    [
        ("dosa, no cheez", {"dairy"}, ()),
        ("bina cheez dosa", {"dairy"}, ()),
        ("dosa cheez nahi", {"dairy"}, ()),
        ("dosa, no egg or cheez", {"egg", "dairy"}, ()),
        ("dosa cheez nahin", {"dairy"}, ()),
        ("dosa cheez nhi", {"dairy"}, ()),
        ("dosa, cheez mat dalna", {"dairy"}, ()),
        ("dosa without any cheez", {"dairy"}, ()),
        ("allergic to egg and cheez, a dosa", {"egg", "dairy"}, ()),
        ("doodh wali cheez nahi, dosa", {"dairy"}, ()),
        ("bina mirchi ya anda, biryani", {"egg"}, ()),
        ("bina mirchi, eggless cake", {"egg"}, ()),
        ("bina masala, vegan dessert", {"egg", "dairy"}, ()),
        ("bina mirchi, moongfali", {"peanut"}, ()),
        ("biryani bina mirchi ya chicken", set(), ("chicken",)),
        ("biryani bina masala aur gosht", set(), ("mutton",)),
    ],
)
def test_hinglish_refusals_reach_past_the_spice(
    text: str, avoid: set[str], refused: tuple[str, ...]
):
    out = read(text)
    assert set(out.diet.exclude) == avoid
    assert tuple(p.split()[-1] for p in out.diet.not_applied) == refused
    assert not set(refused) & set(out.words)


def test_no_meat_after_no_chilli_is_vegetarian():
    assert read("bina mirchi ya meat, biryani").diet.veg_only


@pytest.mark.parametrize("text", ["bina mirchi, veg biryani", "bina mirchi aur veg biryani"])
def test_a_diet_after_no_chilli_is_still_a_diet(text: str):
    out = read(text)
    assert out.diet.veg_only and out.words == ["biryani"] and out.spice.maximum == 2
    assert read("bina mirchi, jain thali").diet.jain_only
    assert read("bina mirchi, chicken biryani").words == ["chicken", "biryani"]


@pytest.mark.parametrize("text", ["meat ki cheez nahi, biryani", "chicken ki cheez nahi, dosa"])
def test_cheez_is_also_a_thing(text: str):
    out = read(text)
    assert "dairy" not in out.diet.exclude
    assert out.diet.veg_only or out.diet.not_applied == ("no chicken",)


def test_a_short_word_in_a_sentence_is_not_the_start_of_a_dish():
    assert read("aaj man hai kuch khane ka").words == [] or "man" not in read("man hai").words
    assert read("what is up with the dal").words == ["dal"]
    assert read("pan").words == ["pan"]  # typed into the search box


# --- what a real Hinglish chat said, and was misread ---


@pytest.mark.parametrize(
    "text",
    [
        "acha chal wo paneer wala hi de de",
        "wo paneer wala dikha",
        "wo peanut chikki wali bhej do",
        "wo egg roll nahi milega?",
        "prawn curry nahi mil raha",
        "paneer nahi hai kya",
        "butter chicken nahi milega?",
        "gulab jamun nhi h kya??",
        "yes some paneer thing",
        "don't remove the paneer, just tell me total",
        "do not skip the egg",
        "paneer mat hatana",
        "get me an egg thing",
    ],
)
def test_that_one_and_is_there_leave_nothing_out(text: str):
    assert set(read(text).diet.exclude) == set()


def test_is_there_keeps_the_dish():
    assert read("butter chicken nahi milega?").words == ["butter", "chicken"]
    assert read("gulab jamun nhi h kya??").words == ["gulab", "jamun"]


@pytest.mark.parametrize(
    ("text", "avoid"),
    [
        ("he has an egg thing, get us a biryani", {"egg"}),
        ("I have a peanut thing", {"peanut"}),
        ("biryani wo nuts", NUTS),
        ("dosa wo dairy", {"dairy"}),
        ("hi, dosa wo dairy", {"dairy"}),
        ("remove the paneer", {"dairy"}),
        ("don't add peanuts", {"peanut"}),
        ("paneer hata do", {"dairy"}),
        ("peanut mat dalna", {"peanut"}),
        ("dosa wo penuts", {"peanut"}),
        ("biryani wo egs", {"egg"}),
        ("biryani wo any egg", {"egg"}),
        ("dosa wo the peanuts", {"peanut"}),
        ("something spicy wo nuts", NUTS),
        ("mujhe khana chahiye wo nuts", NUTS),
        ("do dosa wo nuts bhai", NUTS),
        ("dosa wo peanuts de do", {"peanut"}),
        ("biryani wo egg and dairy", {"egg", "dairy"}),
        ("peanut nahi hai kya", {"peanut"}),
        ("biryani me egg nahi hai kya", {"egg"}),
        ("nuts nahi milega na", NUTS),
        ("isme peanut nahi hai kya?", {"peanut"}),
        ("wo jisme peanut nahi ho", {"peanut"}),
        ("paneer nahi chahiye", {"dairy"}),
        ("wo bina paneer wala de do", {"dairy"}),
        ("mujhe peanut se allergy hai, wo mat dena", {"peanut"}),
    ],
)
def test_what_is_to_be_left_out_still_is(text: str, avoid: set[str]):
    assert set(read(text).diet.exclude) == avoid


def test_a_sweet_dessert_is_a_dessert():
    assert read("sweet dessert under 300").words == ["dessert"]
