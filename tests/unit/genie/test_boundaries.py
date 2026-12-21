"""Genie reaches carts and orders only through /mcp, never through the core services.

The exceptions are the two read-only quote lookups: the pending quote, and what became of
a quote the chat showed (its status and the order it placed).
"""

import ast
from pathlib import Path

GENIE = Path(__file__).resolve().parents[3] / "twiggy" / "genie"
SERVICES = {"twiggy.core.cart", "twiggy.core.orders", "twiggy.core.quotes"}
ALLOWED = {
    "twiggy.core.quotes": {"get_pending_quote", "PendingQuote", "get_quote_outcome", "QuoteOutcome"}
}


def _violations(source: str) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [alias.name for alias in node.names if alias.name in SERVICES]
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            if node.module in SERVICES:
                allowed = ALLOWED.get(node.module, set())
                found += [
                    f"{node.module}.{alias.name}"
                    for alias in node.names
                    if alias.name not in allowed
                ]
            elif node.module == "twiggy.core":
                found += [
                    f"twiggy.core.{alias.name}"
                    for alias in node.names
                    if f"twiggy.core.{alias.name}" in SERVICES
                ]
    return found


def test_genie_does_not_import_cart_quote_or_order_services():
    modules = sorted(GENIE.rglob("*.py"))
    assert modules, GENIE
    problems = {
        str(path.relative_to(GENIE)): bad
        for path in modules
        if (bad := _violations(path.read_text()))
    }
    assert problems == {}


def test_the_check_catches_what_it_should():
    assert _violations("from twiggy.core.cart import add_to_cart") == [
        "twiggy.core.cart.add_to_cart"
    ]
    assert _violations("import twiggy.core.orders") == ["twiggy.core.orders"]
    assert _violations("from twiggy.core import quotes") == ["twiggy.core.quotes"]
    assert _violations("from twiggy.core.quotes import preview_order") == [
        "twiggy.core.quotes.preview_order"
    ]
    assert _violations("from twiggy.core.quotes import get_pending_quote, PendingQuote") == []
    assert _violations("from twiggy.core.quotes import get_quote_outcome, QuoteOutcome") == []
    assert _violations("from twiggy.core.tokens import mint_internal_token") == []
