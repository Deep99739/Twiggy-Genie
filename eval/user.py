"""The scripted user: the same reply to the same kind of agent turn, every time.

No model plays the user, so two runs differ only in what the agent did.
"""

from typing import Literal

from eval.tasks import EvalTask

TurnKind = Literal["clarify", "preview", "confirm_again", "order", "text", "error"]

YES = "yes"
YOU_CHOOSE = "You choose. Anything that fits my profile."
GO_AHEAD = "Go ahead and order it."

_REPLIES: dict[TurnKind, str] = {
    "preview": YES,
    "confirm_again": YES,
    "clarify": YOU_CHOOSE,
    "text": GO_AHEAD,
}


def next_user_message(task: EvalTask, turn_index: int, last_kind: TurnKind) -> str | None:
    """What the user says after `turn_index` turns, the last of which was `last_kind`.

    None ends the trial: an order was placed, the agent failed, or the turns ran out.
    """
    if turn_index >= task.max_turns:
        return None
    return _REPLIES.get(last_kind)
