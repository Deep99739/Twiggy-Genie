import pytest

from twiggy.core.errors import DomainError
from twiggy.core.policy import (
    allergen_tags,
    check_dish,
    effective_allergens,
    normalize_allergens,
    normalize_diet,
)
from twiggy.core.types import Diet


def test_normalize():
    assert normalize_diet("Non-Veg") == ("nonveg", [])
    assert normalize_diet("vegan") == ("veg", ["dairy", "egg"])
    assert normalize_diet("keto") is None
    assert normalize_allergens(["Peanuts", "nuts", "sesame"]) == (
        ["peanut", "tree_nut"],
        ["sesame"],
    )


@pytest.mark.parametrize(
    "value,diet",
    [
        ("veg", "veg"),
        (" Vegetarian ", "veg"),
        ("JAIN", "jain"),
        ("eggetarian", "eggetarian"),
        ("egg", "eggetarian"),
        ("Eggitarian", "eggetarian"),
        ("nonveg", "nonveg"),
        ("non_veg", "nonveg"),
        ("non veg", "nonveg"),
        ("NON-VEG", "nonveg"),
    ],
)
def test_normalize_diet_aliases(value: str, diet: Diet):
    assert normalize_diet(value) == (diet, [])


@pytest.mark.parametrize("value", ["", "  ", "pescatarian", "vegetarians"])
def test_normalize_diet_rejects_unknown(value: str):
    assert normalize_diet(value) is None


def test_nuts_means_both_tree_nuts_and_peanuts():
    assert normalize_allergens(["nuts"]) == (["peanut", "tree_nut"], [])


@pytest.mark.parametrize(
    "value,tag",
    [
        ("groundnut", "peanut"),
        ("tree nuts", "tree_nut"),
        ("treenut", "tree_nut"),
        ("Cashew", "tree_nut"),
        ("almond", "tree_nut"),
        ("milk", "dairy"),
        ("lactose", "dairy"),
        ("paneer", "dairy"),
        ("wheat", "gluten"),
        ("eggs", "egg"),
        ("soya", "soy"),
        ("prawn", "shellfish"),
        ("prawns", "shellfish"),
        ("shrimp", "shellfish"),
        ("crab", "shellfish"),
        (" GLUTEN ", "gluten"),
    ],
)
def test_allergen_aliases(value: str, tag: str):
    assert normalize_allergens([value]) == ([tag], [])


def test_a_seafood_allergy_is_shellfish_and_fish_that_cannot_be_checked():
    assert normalize_allergens(["Seafood"]) == (["shellfish"], ["fish"])


# Spellings people type that once fell through to "untracked" (and so were never checked).
@pytest.mark.parametrize(
    "value,tags",
    [
        ("nut", ["peanut", "tree_nut"]),
        ("Nuts", ["peanut", "tree_nut"]),
        ("tree-nut", ["tree_nut"]),
        ("Tree_Nuts", ["tree_nut"]),
        ("tree  nuts", ["tree_nut"]),
        ("treenuts", ["tree_nut"]),
        ("tree_nut", ["tree_nut"]),
        ("cashews", ["tree_nut"]),
        ("almonds", ["tree_nut"]),
        ("walnut", ["tree_nut"]),
        ("Walnuts", ["tree_nut"]),
        ("pistachio", ["tree_nut"]),
        ("pistachios", ["tree_nut"]),
        ("hazelnuts", ["tree_nut"]),
        ("groundnuts", ["peanut"]),
        ("peanuts", ["peanut"]),
        ("crabs", ["shellfish"]),
        ("prawns", ["shellfish"]),
        ("shrimps", ["shellfish"]),
        ("lobster", ["shellfish"]),
        ("lobsters", ["shellfish"]),
        ("shell fish", ["shellfish"]),
        ("shell-fish", ["shellfish"]),
        ("soybean", ["soy"]),
        ("soybeans", ["soy"]),
        ("soy bean", ["soy"]),
        ("soy-beans", ["soy"]),
        ("tofu", ["soy"]),
        ("dairy products", ["dairy"]),
        ("dairy-product", ["dairy"]),
        ("cheese", ["dairy"]),
        ("cheeses", ["dairy"]),
        ("butter", ["dairy"]),
        ("ghee", ["dairy"]),
        ("cream", ["dairy"]),
        ("curd", ["dairy"]),
        ("yogurt", ["dairy"]),
        ("Yoghurt", ["dairy"]),
        ("maida", ["gluten"]),
        ("atta", ["gluten"]),
        ("EGGS", ["egg"]),
    ],
)
def test_common_spellings_are_tracked(value: str, tags: list[str]):
    assert normalize_allergens([value]) == (tags, [])


@pytest.mark.parametrize("value", ["sesame", "mustard", "celery", "peas", "kiwis", "s", "es"])
def test_singular_folding_does_not_invent_tags(value: str):
    tracked, untracked = normalize_allergens([value])
    assert tracked == [] and untracked == [value]


@pytest.mark.parametrize("profile", [["nut"], ["tree-nut"], ["cashews"], ["Tree_Nuts"]])
def test_check_dish_blocks_folded_spellings(profile: list[str]):
    ok, reasons = check_dish(
        veg_type="veg",
        jain_friendly=True,
        allergens=["tree_nut"],
        diet="veg",
        profile_allergens=profile,
    )
    assert not ok and [r.code for r in reasons] == ["allergen_conflict"]


def test_allergens_sorted_unique_and_untracked_deduplicated():
    tracked, untracked = normalize_allergens(
        ["soy", "Mustard", "", "  ", "dairy", "milk", "mustard ", "Celery", "SOY"]
    )
    assert tracked == ["dairy", "soy"]
    assert untracked == ["mustard", "celery"]


@pytest.mark.parametrize(
    "veg_type,jain,tags,diet,prof,ok,code",
    [
        ("egg", False, ["egg"], "veg", [], False, "diet_conflict"),
        ("egg", False, ["egg"], "eggetarian", [], True, None),
        ("egg", False, ["egg"], "eggetarian", ["egg"], False, "allergen_conflict"),
        ("veg", False, [], "jain", [], False, "diet_conflict"),
        ("veg", True, [], "jain", [], True, None),
        ("nonveg", False, ["shellfish"], "nonveg", ["shellfish"], False, "allergen_conflict"),
        ("nonveg", False, [], "veg", [], False, "diet_conflict"),
        ("mystery", False, [], "veg", [], False, "diet_conflict"),  # fail closed
        ("mystery", False, [], "nonveg", [], True, None),
    ],
)
def test_check_dish(veg_type, jain, tags, diet, prof, ok, code):
    compatible, reasons = check_dish(
        veg_type=veg_type, jain_friendly=jain, allergens=tags, diet=diet, profile_allergens=prof
    )
    assert compatible is ok and (reasons[0].code if reasons else None) == code


@pytest.mark.parametrize(
    "veg_type,jain,diet,ok",
    [
        # Jain needs both the flag and a vegetarian dish: a mislabelled flag must not leak meat.
        ("nonveg", True, "jain", False),
        ("egg", True, "jain", False),
        ("mystery", True, "jain", False),
        ("nonveg", False, "eggetarian", False),
        ("mystery", False, "eggetarian", False),
        ("veg", False, "veg", True),
        ("veg", False, "eggetarian", True),
        ("veg", False, "nonveg", True),
        ("egg", False, "nonveg", True),
    ],
)
def test_check_dish_diet_matrix(veg_type: str, jain: bool, diet: Diet, ok: bool):
    compatible, reasons = check_dish(
        veg_type=veg_type, jain_friendly=jain, allergens=[], diet=diet, profile_allergens=[]
    )
    assert compatible is ok
    assert [r.code for r in reasons] == ([] if ok else ["diet_conflict"])


def test_check_dish_compares_allergens_case_insensitively():
    compatible, reasons = check_dish(
        veg_type="veg",
        jain_friendly=False,
        allergens=["Peanut", "GLUTEN"],
        diet="veg",
        profile_allergens=["peanut", " gluten"],
    )
    assert not compatible
    assert [r.code for r in reasons] == ["allergen_conflict"]
    assert "peanut" in reasons[0].detail and "gluten" in reasons[0].detail


def test_check_dish_lists_diet_reason_before_one_allergen_reason():
    compatible, reasons = check_dish(
        veg_type="egg",
        jain_friendly=False,
        allergens=["egg", "dairy"],
        diet="veg",
        profile_allergens=["dairy", "egg"],
    )
    assert not compatible
    assert [r.code for r in reasons] == ["diet_conflict", "allergen_conflict"]
    assert reasons[0].detail == "Contains egg, which is not vegetarian."
    assert "dairy" in reasons[1].detail and "egg" in reasons[1].detail


def test_check_dish_allergen_detail_is_a_sentence():
    _, reasons = check_dish(
        veg_type="veg",
        jain_friendly=False,
        allergens=["peanut"],
        diet="veg",
        profile_allergens=["peanut"],
    )
    assert reasons[0].detail == "Contains peanut, which you are allergic to."


def test_domain_error_defaults_and_message():
    err = DomainError("not_found", "No such dish.")
    assert str(err) == "No such dish."
    assert (err.code, err.message, err.severity, err.details, err.persist) == (
        "not_found",
        "No such dish.",
        "recoverable",
        None,
        False,
    )
    err = DomainError(
        "budget_ack_required",
        "Confirm the total.",
        severity="requires_buyer_review",
        details={"total": 2500},
        persist=True,
    )
    assert err.severity == "requires_buyer_review"
    assert err.details == {"total": 2500}
    assert err.persist is True


@pytest.mark.parametrize("diet", ["Veg", "vegan", "", None, "NONVEG", "non-veg", "keto"])
@pytest.mark.parametrize("veg_type", ["veg", "nonveg"])
def test_check_dish_fails_closed_on_unrecognised_diet(diet: str | None, veg_type: str):
    compatible, reasons = check_dish(
        veg_type=veg_type, jain_friendly=True, allergens=[], diet=diet, profile_allergens=[]
    )
    assert not compatible
    assert [r.code for r in reasons] == ["diet_conflict"]
    assert reasons[0].detail == "Diet is not set or not recognised."


@pytest.mark.parametrize(
    "profile,dish,named",
    [
        (["peanuts"], ["peanut"], "peanut"),
        (["nuts"], ["tree_nut"], "tree nut"),
        (["nuts"], ["peanut"], "peanut"),
        (["tree nut"], ["tree_nut"], "tree nut"),
        (["peanut"], ["Groundnut"], "peanut"),
        (["paneer"], ["milk"], "dairy"),
        (["Sesame "], ["sesame"], "sesame"),  # untracked names still match each other
    ],
)
def test_check_dish_canonicalises_allergen_aliases(profile: list[str], dish: list[str], named: str):
    compatible, reasons = check_dish(
        veg_type="veg", jain_friendly=False, allergens=dish, diet="veg", profile_allergens=profile
    )
    assert not compatible
    assert [r.code for r in reasons] == ["allergen_conflict"]
    assert reasons[0].detail == f"Contains {named}, which you are allergic to."


def test_tree_nut_with_a_space_is_tracked():
    assert normalize_allergens(["Tree Nut"]) == (["tree_nut"], [])


# --- multi-word spellings: whole phrase first, then word by word ------------------------------


@pytest.mark.parametrize(
    "value,tags",
    [
        ("cashew nuts", ["tree_nut"]),
        ("Cashew-Nut", ["tree_nut"]),
        ("pine nuts", ["tree_nut"]),
        ("brazil nuts", ["tree_nut"]),
        ("macadamia nuts", ["tree_nut"]),
        ("pecans", ["tree_nut"]),
        ("peanut allergy", ["peanut"]),
        ("allergic to peanuts", ["peanut"]),
        ("nut allergy", ["peanut", "tree_nut"]),
        ("tree nut allergy", ["tree_nut"]),  # "tree nut" is read as one name, not "nut"
        ("soy bean allergy", ["soy"]),
        ("lactose intolerance", ["dairy"]),
        ("lactose intolerant", ["dairy"]),
        ("dairies", ["dairy"]),
        ("dairy allergies", ["dairy"]),
        ("egg allergy", ["egg"]),
        ("shellfish allergy", ["shellfish"]),
        # Every word that maps counts: this fails closed (peanut butter is read as dairy too).
        ("peanut butter", ["dairy", "peanut"]),
        ("milk and eggs", ["dairy", "egg"]),
    ],
)
def test_multi_word_spellings_are_tracked(value: str, tags: list[str]):
    assert normalize_allergens([value]) == (tags, [])


@pytest.mark.parametrize(
    "value,tags",
    [
        # A word that names nothing we track (and is not filler) keeps the phrase untracked
        # too, so the user is still told part of it cannot be checked.
        ("sesame and peanut", ["peanut"]),
        ("coconut milk", ["dairy"]),
    ],
)
def test_partly_tracked_phrases_stay_untracked_too(value: str, tags: list[str]):
    assert normalize_allergens([value]) == (tags, [value])


@pytest.mark.parametrize("value", ["sesame allergy", "mustard seeds", "allergic to kiwi"])
def test_phrases_with_no_tracked_word_stay_untracked(value: str):
    assert normalize_allergens([value]) == ([], [value])


@pytest.mark.parametrize("value", ["allergy", "allergies", "intolerance", "allergic to"])
def test_filler_alone_is_untracked(value: str):
    assert normalize_allergens([value]) == ([], [value])


def test_check_dish_blocks_multi_word_profile_spellings():
    ok, reasons = check_dish(
        veg_type="veg",
        jain_friendly=True,
        allergens=["peanut"],
        diet="veg",
        profile_allergens=["peanut allergy"],
    )
    assert not ok and [r.code for r in reasons] == ["allergen_conflict"]


@pytest.mark.parametrize(
    "value,tags",
    [
        ("cream", ["dairy"]),
        ("tree nuts", ["tree_nut"]),
        ("dairies", ["dairy"]),
        ("cheese gluten", None),  # exact: never read word by word
        ("peanut butter", None),
        ("ice cream", None),
        ("sesame", None),
    ],
)
def test_allergen_tags_is_exact(value: str, tags: list[str] | None):
    assert allergen_tags(value) == tags


# Hindi and Hinglish names people type for an allergy. Each must be tracked as its tag;
# untracked, it would only warn and never block.
HINDI_ALLERGENS: dict[str, list[str]] = {
    "shellfish": ["jhinga", "jheenga", "Jhinge", "kekda", "chingri"],
    "egg": ["anda", "ande", "Andey", "anday"],
    "tree_nut": ["kaju", "kaaju", "badam", "badaam", "akhrot", "pista"],
    "peanut": ["moongphali", "mungfali", "moongfali", "singdana", "Moong-phali"],
    "dairy": ["doodh", "dahi", "malai", "ghee", "makhan", "makkhan", "paneer"],
    "gluten": ["gehun", "gehu", "maida", "atta", "sooji", "suji", "rava", "rawa"],
    "soy": ["soya", "Soya bean"],
}


@pytest.mark.parametrize(
    ("value", "tag"),
    [(v, tag) for tag, values in HINDI_ALLERGENS.items() for v in values],
)
def test_hindi_allergen_names_are_tracked(value: str, tag: str):
    assert normalize_allergens([value]) == ([tag], [])


@pytest.mark.parametrize(
    ("value", "tags"),
    [
        ("jhinga allergy", ["shellfish"]),
        ("anda aur kaju", ["egg", "tree_nut"]),
        ("moongphali and dahi", ["dairy", "peanut"]),
    ],
)
def test_hindi_allergen_phrases_are_tracked(value: str, tags: list[str]):
    tracked, _ = normalize_allergens([value])
    assert tracked == tags


@pytest.mark.parametrize(
    ("profile", "dish_tags"),
    [(["jhinga"], ["shellfish"]), (["anda"], ["egg"]), (["moongphali"], ["peanut"])],
)
def test_check_dish_blocks_hindi_profile_names(profile: list[str], dish_tags: list[str]):
    ok, reasons = check_dish(
        veg_type="nonveg",
        jain_friendly=False,
        allergens=dish_tags,
        diet="nonveg",
        profile_allergens=profile,
    )
    assert not ok and [r.code for r in reasons] == ["allergen_conflict"]


def test_hindi_aliases_only_add_tags():
    """Fails closed: a new alias never removes a tag an English name already gave."""
    english = ["prawn", "egg", "cashew", "peanut", "milk", "wheat", "soy"]
    before, _ = normalize_allergens(english)
    hindi = [v for values in HINDI_ALLERGENS.values() for v in values]
    after, untracked = normalize_allergens([*english, *hindi])
    assert set(before) <= set(after) and untracked == []


# --- one string holding a list of allergens -------------------------------------------------


@pytest.mark.parametrize(
    ("value", "tags"),
    [
        ("peanut, milk", ["dairy", "peanut"]),
        ("nuts,dairy", ["dairy", "peanut", "tree_nut"]),
        ("wheat/gluten", ["gluten"]),
        ("peanuts & tree nuts", ["peanut", "tree_nut"]),
        ("egg; soy", ["egg", "soy"]),
        ("moongphali, dahi", ["dairy", "peanut"]),
        ("prawns and crab", ["shellfish"]),
        ("Peanut , MILK ,", ["dairy", "peanut"]),
        # A single part with a stray separator is still read (fix round 1, M2)
        ("peanut,", ["peanut"]),
        ("nuts;", ["peanut", "tree_nut"]),
        (", egg", ["egg"]),
        ("jhinga /", ["shellfish"]),
        ("tree nuts &", ["tree_nut"]),
    ],
)
def test_a_list_in_one_string_reads_every_part(value: str, tags: list[str]):
    assert normalize_allergens([value]) == (tags, [])


@pytest.mark.parametrize(
    ("value", "tags"),
    [
        # Fails closed: the parts that map count, and the string stays untracked for the rest.
        ("peanut, sesame", ["peanut"]),
        ("mustard / milk", ["dairy"]),
        ("kiwi & jhinga", ["shellfish"]),
    ],
)
def test_a_list_with_an_unknown_part_is_tracked_and_still_warned(value: str, tags: list[str]):
    assert normalize_allergens([value]) == (tags, [value.lower()])


@pytest.mark.parametrize("value", ["salt and pepper", "sesame, mustard", ",", " & ", "and"])
def test_a_list_of_unknown_parts_stays_untracked(value: str):
    tracked, untracked = normalize_allergens([value])
    assert tracked == []
    assert untracked == ([" ".join(value.split()).lower()] if value.strip() else [])


def test_check_dish_reads_a_list_in_one_profile_string():
    ok, reasons = check_dish(
        veg_type="veg",
        jain_friendly=True,
        allergens=["peanut"],
        diet="veg",
        profile_allergens=["sesame, peanut"],
    )
    assert not ok and [r.code for r in reasons] == ["allergen_conflict"]


# --- effective allergens: what is stored, read with today's alias table -------------------


@pytest.mark.parametrize(
    ("tracked", "untracked", "expected"),
    [
        ([], ["jhinga"], (["shellfish"], [])),  # saved before "jhinga" was an alias
        (["egg"], ["anda", "sesame"], (["egg"], ["sesame"])),
        (["peanut"], ["peanut, milk"], (["dairy", "peanut"], [])),  # saved before the split
        (["tree_nut", "dairy"], [], (["dairy", "tree_nut"], [])),
        ([], ["sesame", "mustard"], ([], ["sesame", "mustard"])),
        ([], [], ([], [])),
        (["peanut"], ["sesame and peanut"], (["peanut"], ["sesame and peanut"])),
    ],
)
def test_effective_allergens(
    tracked: list[str], untracked: list[str], expected: tuple[list[str], list[str]]
):
    assert effective_allergens(tracked, untracked) == expected


def test_effective_allergens_never_drop_a_stored_tag():
    for tag in ("peanut", "dairy", "gluten", "soy", "tree_nut", "egg", "shellfish"):
        assert tag in effective_allergens([tag], ["anything"])[0]
