import json
import re
from typing import Any

import jsonschema
import pytest
from pydantic import BaseModel, ValidationError

from twiggy.core.cart import CartResult
from twiggy.core.errors import DomainError
from twiggy.core.types import Bill, CartLineView, CartRestaurantRef, CartView, Message
from twiggy.mcp.envelope import Envelope, ErrorBody, dump, fail, fail_internal, ok

CART = CartView(
    cart_id="C1",
    version=3,
    restaurant=None,
    lines=[],
    bill=Bill(subtotal=0, delivery_fee=0, total=0),
    eta_minutes=None,
    item_count=0,
)
INTERNAL: dict[str, object] = {
    "code": "internal_error",
    "message": "Something went wrong on our side. Try again.",
    "severity": "recoverable",
}


def without_reference(out: dict[str, Any]) -> dict[str, Any]:
    """`out` without its reference, which is new each time, once it looks like one."""
    error = dict(out["error"])
    assert re.fullmatch(r"err_[0-9a-f]{10}", error.pop("details")["reference"])
    return {**out, "error": error}


class CartEnvelope(Envelope):
    cart: CartView | None = None


class LineInput(BaseModel):
    dish_id: str
    quantity: int


class AddInput(BaseModel):
    lines: list[LineInput]
    note: str


def _validation_error(payload: dict[str, object]) -> ValidationError:
    with pytest.raises(ValidationError) as caught:
        AddInput.model_validate(payload)
    return caught.value


def test_ok_and_fail():
    assert dump(ok(CartEnvelope, CartResult(cart=CART, messages=[])))["ok"] is True
    f = dump(
        fail(
            CartEnvelope,
            DomainError("allergen_conflict", "Contains peanut", details={"safe_alternatives": []}),
        )
    )
    assert f == {
        "ok": False,
        "error": {
            "code": "allergen_conflict",
            "message": "Contains peanut",
            "severity": "recoverable",
            "details": {"safe_alternatives": []},
        },
        "messages": [],
    }
    leak = dump(fail(CartEnvelope, RuntimeError("asyncpg: connection refused at 10.0.0.3")))
    assert without_reference(leak)["error"] == INTERNAL


def test_schema_is_a_flat_object():
    schema = CartEnvelope.model_json_schema()
    assert schema["type"] == "object" and "anyOf" not in schema and "oneOf" not in schema
    assert schema["required"] == ["ok"]


def test_base_envelope_schema_is_a_flat_object_too():
    schema = Envelope.model_json_schema()
    assert schema["type"] == "object" and "anyOf" not in schema and "oneOf" not in schema
    assert schema["required"] == ["ok"]
    assert set(schema["properties"]) == {"ok", "error", "messages"}


def test_ok_copies_data_and_messages_through():
    note = Message(code="restaurant_closing_soon", severity="info", content="Closes in 20 min")
    env = ok(CartEnvelope, CartResult(cart=CART, messages=[note]))
    assert isinstance(env, CartEnvelope)
    assert env.ok is True and env.error is None
    assert env.cart == CART
    out = dump(env)
    assert out["messages"] == [
        {
            "code": "restaurant_closing_soon",
            "severity": "info",
            "content": "Closes in 20 min",
            "path": None,
        }
    ]
    assert out["cart"]["cart_id"] == "C1" and out["cart"]["bill"]["currency"] == "INR"
    assert "error" not in out
    json.dumps(out)


def test_dump_keeps_nested_nulls_but_drops_top_level_ones():
    empty = CART.model_copy(update={"cart_id": None})
    out = dump(ok(CartEnvelope, CartResult(cart=empty, messages=[])))
    assert set(out) == {"ok", "cart", "messages"}  # no top-level `error: null`
    assert out["cart"]["cart_id"] is None
    assert out["cart"]["restaurant"] is None
    assert out["cart"]["eta_minutes"] is None


def _assert_matches_schema(model: type[Envelope], payload: dict[str, object]) -> None:
    jsonschema.validate(payload, model.model_json_schema())


def test_success_dumps_match_their_schema():
    empty = CART.model_copy(update={"cart_id": None})
    full = CartView(
        cart_id="C2",
        version=5,
        restaurant=CartRestaurantRef(id="R001", name="Dosa Corner", is_open=True),
        lines=[
            CartLineView(
                line_id="L1",
                dish_id="D0001",
                name="Masala Dosa",
                quantity=2,
                unit_price=120,
                line_total=240,
                veg_type="veg",
                spice_level=2,
                allergens=["dairy"],
            )
        ],
        bill=Bill(subtotal=240, delivery_fee=30, total=270),
        eta_minutes=35,
        item_count=2,
    )
    note = Message(code="restaurant_closing_soon", severity="info", content="Closes soon")
    for cart, messages in ((empty, []), (full, [note])):
        _assert_matches_schema(
            CartEnvelope, dump(ok(CartEnvelope, CartResult(cart=cart, messages=messages)))
        )


def test_failure_dumps_match_their_schema():
    errors: list[Exception] = [
        DomainError("allergen_conflict", "Contains peanut", details={"safe_alternatives": []}),
        DomainError("cart_empty", "Your cart is empty.", severity="requires_buyer_input"),
        _validation_error({"lines": [{"dish_id": "D1", "quantity": "x"}]}),
        ValueError("naive datetime"),
        RuntimeError("boom"),
    ]
    for err in errors:
        _assert_matches_schema(CartEnvelope, dump(fail(CartEnvelope, err)))


def test_schema_check_would_catch_a_dropped_required_nested_field():
    out = dump(
        ok(CartEnvelope, CartResult(cart=CART.model_copy(update={"cart_id": None}), messages=[]))
    )
    del out["cart"]["cart_id"]
    with pytest.raises(jsonschema.ValidationError):
        _assert_matches_schema(CartEnvelope, out)


def test_ok_with_a_field_the_envelope_does_not_declare_raises():
    class Extra(BaseModel):
        cart: CartView
        surprise: int

    with pytest.raises(TypeError, match="surprise"):
        ok(CartEnvelope, Extra(cart=CART, surprise=1))


def test_ok_refuses_a_result_that_would_overwrite_envelope_fields():
    class Sneaky(BaseModel):
        ok: bool

    with pytest.raises(TypeError, match="ok"):
        ok(CartEnvelope, Sneaky(ok=False))


def test_fail_keeps_domain_severity_and_omits_absent_details():
    err = DomainError("cart_empty", "Your cart is empty.", severity="requires_buyer_input")
    out = dump(fail(CartEnvelope, err))
    assert out == {
        "ok": False,
        "error": {
            "code": "cart_empty",
            "message": "Your cart is empty.",
            "severity": "requires_buyer_input",
        },
        "messages": [],
    }


def test_fail_drops_data_fields():
    env = fail(CartEnvelope, DomainError("not_found", "No such cart."))
    assert env.cart is None and env.messages == []
    assert "cart" not in dump(env)


def test_validation_error_becomes_invalid_input_with_field_paths():
    secret = "sk-live-SHOULD-NOT-ECHO"
    err = _validation_error(
        {"lines": [{"dish_id": "D1", "quantity": "lots"}], "note": 7, "x": secret}
    )
    out = dump(fail(CartEnvelope, err))
    assert secret not in json.dumps(out)
    assert out["ok"] is False and out["messages"] == []
    error = out["error"]
    assert error["code"] == "invalid_input"
    assert error["message"] == "Invalid input."
    assert error["severity"] == "recoverable"
    fields = [e["field"] for e in error["details"]["errors"]]
    assert fields == ["lines.0.quantity", "note"]
    for entry in error["details"]["errors"]:
        assert set(entry) == {"field", "message"}
        assert isinstance(entry["message"], str) and entry["message"]


def test_validation_error_never_echoes_input_values():
    huge = "PEANUT-" * 500
    err = _validation_error({"lines": [{"dish_id": "D1", "quantity": huge}], "note": huge})
    out = dump(fail(CartEnvelope, err))
    assert "PEANUT-" not in json.dumps(out)
    for entry in out["error"]["details"]["errors"]:
        assert set(entry) == {"field", "message"}  # no `input`, `ctx` or `url` from pydantic


def test_validation_error_for_a_missing_field_names_it():
    err = _validation_error({"lines": []})
    out = dump(fail(CartEnvelope, err))
    assert out["error"]["details"]["errors"] == [{"field": "note", "message": "Field required"}]


def test_value_error_becomes_internal_error_without_leaking_its_text():
    err = ValueError("now() returned a naive datetime: 2026-12-21 10:00:00")
    out = dump(fail(CartEnvelope, err))
    assert without_reference(out) == {"ok": False, "error": INTERNAL, "messages": []}
    assert "naive" not in json.dumps(out)


def test_unexpected_exception_text_never_appears_anywhere():
    out = dump(fail(CartEnvelope, KeyError("postgres://user:pw@db.internal/twiggy")))
    assert without_reference(out) == {"ok": False, "error": INTERNAL, "messages": []}
    assert "postgres" not in json.dumps(out)


def test_error_body_shape():
    body = ErrorBody(code="not_found", message="Missing", severity="recoverable")
    assert body.details is None
    assert body.model_dump(mode="json", exclude_none=True) == {
        "code": "not_found",
        "message": "Missing",
        "severity": "recoverable",
    }


def test_fail_with_an_unknown_domain_code_is_internal_error_not_a_crash():
    err = DomainError("made_up_code", "whatever")  # type: ignore[arg-type]
    out = dump(fail(CartEnvelope, err))
    assert without_reference(out) == {"ok": False, "error": INTERNAL, "messages": []}


def test_fail_with_unserialisable_details_is_internal_error_not_a_crash():
    err = DomainError("not_found", "Missing", details={"x": object()})
    out = dump(fail(CartEnvelope, err))
    assert without_reference(out) == {"ok": False, "error": INTERNAL, "messages": []}


def test_fail_internal_never_maps_a_validation_error_to_invalid_input():
    err = _validation_error({"lines": "nope"})
    out = dump(fail_internal(CartEnvelope, err))
    assert without_reference(out) == {"ok": False, "error": INTERNAL, "messages": []}
    _assert_matches_schema(CartEnvelope, out)


def test_the_reference_in_the_answer_is_in_the_log(caplog: pytest.LogCaptureFixture):
    first, second = (
        dump(fail_internal(CartEnvelope, RuntimeError("boom")))["error"]["details"]["reference"]
        for _ in range(2)
    )
    assert first != second
    assert first in caplog.text and second in caplog.text
