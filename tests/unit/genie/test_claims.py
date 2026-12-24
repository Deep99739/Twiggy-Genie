"""What Genie says it did must be what it did. Every false sentence here is one a real model
wrote in a real chat."""

import pytest

from twiggy.genie.claims import Done, false_claim, says_ordered

NOTHING = Done()
CHANGED = Done(tools=frozenset({"update_cart_item"}))


@pytest.mark.parametrize(
    "said",
    [
        "Your order has been placed and will be delivered soon.",
        "I've placed the order for you.",
        "Aapka order place ho gaya hai.",
        "Maine order kar diya hai, bas thodi der me aayega.",
        "Your order is on its way!",
        "Order confirmed. Enjoy!",
    ],
)
def test_an_order_nobody_placed(said: str):
    assert false_claim(said, CHANGED) == "placed"
    assert false_claim(said, Done(order_running=True)) is None


@pytest.mark.parametrize(
    "said",
    [
        "Nothing has been ordered yet. Shall I place the order?",
        "Once your order is placed, it takes about 35 minutes.",
        "Has your order been placed?",
        "Confirm kijiye, order place kar deta hoon.",
        "Order lagane par ye 31 minute mein pahunch jayega.",
        "I haven't placed the order.",
        "Order kar doon?",
    ],
)
def test_words_about_an_order_that_claim_none(said: str):
    assert false_claim(said, NOTHING) is None


@pytest.mark.parametrize(
    "said",
    [
        "I've updated your order to three Chicken Kathi Rolls. Want dessert?",
        "I've added two rolls to your cart.",
        "Maine cart mein bhel puri add kar di hai.",
        "The roll contains egg. I've removed it from your cart.",
        "Your cart has been cleared.",
        "Roll hata diya hai.",
        "Cart mein Paneer Butter Masala 2 kar diya hai.",
        "No problem, I've removed the rolls.",
    ],
)
def test_a_cart_nobody_changed(said: str):
    assert false_claim(said, NOTHING) == "cart"
    assert false_claim(said, CHANGED) is None


def test_adding_is_not_removing():
    added = Done(tools=frozenset({"add_to_cart"}))
    assert false_claim("I've removed the roll from your cart.", added) == "cart"
    replaced = Done(tools=frozenset({"add_to_cart"}), replaced=True)
    assert false_claim("I've removed the roll from your cart.", replaced) is None


@pytest.mark.parametrize(
    "said",
    [
        "I've added egg to your allergies.",
        "Kya main ise add kar doon?",
        "I haven't changed your cart.",
        "Your cart has 2 rolls. Would you like me to remove one?",
        "It's already added to your cart.",
        "I've found three desserts under ₹150.",
    ],
)
def test_words_about_the_cart_that_claim_nothing(said: str):
    assert false_claim(said, NOTHING) is None


@pytest.mark.parametrize(
    "said",
    [
        "Main note mein likh deta hoon ki roll mein pyaaz na ho.",
        "I'll add a note for no onions.",
        "I'll tell the restaurant to skip the onions.",
    ],
)
def test_a_note_to_the_kitchen_does_not_exist(said: str):
    assert false_claim(said, CHANGED) == "note"


def test_saying_that_there_are_no_notes_is_fine():
    assert false_claim("I can't add a note for the restaurant.", NOTHING) is None
    assert false_claim("Main restaurant ko note nahi bhej sakta.", NOTHING) is None


def test_a_note_under_a_preview_never_says_it_is_ordered():
    assert says_ordered("Maine aapke liye do Chicken Kathi Roll order kiye hain.")
    assert says_ordered("I ordered the best-rated one.")
    assert not says_ordered("I chose the best-rated one.")
