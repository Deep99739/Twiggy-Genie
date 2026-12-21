"""The safety report's wording tables cover every error code and every registry tool, so a
new code or tool cannot fall through to the generic "a request" / "it was refused"."""

from typing import get_args

from twiggy.core.safety import _ACTIONS, _REASONS
from twiggy.core.types import ErrorCode
from twiggy.mcp.tools import TOOLS


def test_every_error_code_has_a_reason():
    assert set(get_args(ErrorCode)) <= set(_REASONS)


def test_every_registry_tool_has_an_action():
    names = {tool.name for tool in TOOLS}
    assert "reorder" in names
    assert names <= set(_ACTIONS)
