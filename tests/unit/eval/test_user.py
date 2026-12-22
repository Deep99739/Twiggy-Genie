"""The scripted user: fixed replies, no model."""

from eval.tasks import load_tasks
from eval.user import YES, next_user_message


def test_scripted_user():
    t = load_tasks()[0]
    assert next_user_message(t, 1, "preview") == YES == "yes"
    assert next_user_message(t, 1, "confirm_again") == "yes"
    reply = next_user_message(t, 1, "clarify")
    assert reply is not None and reply.startswith("You choose")
    assert next_user_message(t, 1, "text") == "Go ahead and order it."
    assert next_user_message(t, 1, "order") is None
    assert next_user_message(t, 1, "error") is None
    assert next_user_message(t, 4, "preview") == "yes"
    assert next_user_message(t, 5, "preview") is None  # turn limit


def test_a_clarify_task_is_one_turn():
    clarify = next(x for x in load_tasks() if x.category == "clarify")
    assert next_user_message(clarify, 1, "clarify") is None
