"""The one result shape every MCP tool and REST route returns.

Success is `{ok: true, ...data, messages}`; failure is
`{ok: false, error: {code, message, severity, details?}, messages: []}`. Each tool's
output model subclasses `Envelope` and adds its data fields as optional, so the output
schema stays one flat object rather than a root `anyOf`, which some clients reject.

Pure Pydantic: no transport imports, so the API layer can share it.
"""

import logging
import secrets
from typing import Any

from pydantic import BaseModel, ValidationError

from twiggy.core.errors import DomainError
from twiggy.core.types import ErrorCode, Message, Severity

logger = logging.getLogger(__name__)

INTERNAL_ERROR_MESSAGE = "Something went wrong on our side. Try again."
INVALID_INPUT_MESSAGE = "Invalid input."


class ErrorBody(BaseModel):
    code: ErrorCode
    message: str
    severity: Severity
    details: dict[str, Any] | None = None


class Envelope(BaseModel):
    ok: bool
    error: ErrorBody | None = None
    messages: list[Message] = []


def ok[E: Envelope](model: type[E], result: BaseModel) -> E:
    """Wrap a core result in `model` with `ok=True`, copying every field (messages included).

    A result field the envelope does not declare is a programming error, not a runtime
    condition, so it raises instead of being dropped silently.
    """
    names = list(type(result).model_fields)
    reserved = {"ok", "error"} & set(names)
    if reserved:
        raise TypeError(f"{type(result).__name__} must not define {sorted(reserved)}")
    undeclared = [n for n in names if n not in model.model_fields]
    if undeclared:
        raise TypeError(
            f"{model.__name__} does not declare {undeclared} from {type(result).__name__}"
        )
    return model(ok=True, **{n: getattr(result, n) for n in names})


def fail[E: Envelope](model: type[E], err: Exception) -> E:
    """Turn any exception into a failure envelope without leaking internals. Never raises."""
    return model(ok=False, error=_error_body(err), messages=[])


def fail_internal[E: Envelope](model: type[E], err: BaseException) -> E:
    """An `internal_error` envelope for `err`, whatever its type, logged with its traceback.

    The answer carries a reference that is also in the log line and the audit row, so a
    user's "it said err_1a2b3c4d5e" leads straight to what went wrong.

    For failures that are the server's fault even when they look like something else, such
    as a `ValidationError` raised while building a view model: that is not bad input.
    """
    return model(ok=False, error=_internal("unexpected error in tool call", err), messages=[])


def dump(env: Envelope) -> dict[str, Any]:
    """JSON-ready dict of `env`, dropping `None` only where the schema makes a field optional.

    Top-level None fields go (a failure carries no data, a success no `error`), and so does
    `error.details` when absent. Nested data keeps explicit nulls: a nested field typed
    `X | None` with no default is still required by its schema, so dropping it would make
    the result fail validation in clients that check `structuredContent`.
    """
    out = {k: v for k, v in env.model_dump(mode="json").items() if v is not None}
    error = out.get("error")
    if error is not None and error.get("details") is None:
        error.pop("details", None)
    return out


def _internal(what: str, err: BaseException) -> ErrorBody:
    reference = f"err_{secrets.token_hex(5)}"
    logger.error("%s [%s]", what, reference, exc_info=err)
    return ErrorBody(
        code="internal_error",
        message=INTERNAL_ERROR_MESSAGE,
        severity="recoverable",
        details={"reference": reference},
    )


def _error_body(err: Exception) -> ErrorBody:
    if isinstance(err, DomainError):
        try:
            body = ErrorBody(
                code=err.code, message=err.message, severity=err.severity, details=err.details
            )
            body.model_dump(mode="json")  # details must serialise, or dump() would raise later
        except Exception as bad:
            # An unknown code or unserialisable details is a server bug, not the caller's.
            return _internal(f"malformed DomainError {err.code!r}", bad)
        return body
    if isinstance(err, ValidationError):
        # Only the path and pydantic's message: input values may be huge or sensitive.
        errors = [
            {"field": ".".join(str(part) for part in e["loc"]), "message": e["msg"]}
            for e in err.errors(include_url=False, include_context=False, include_input=False)
        ]
        return ErrorBody(
            code="invalid_input",
            message=INVALID_INPUT_MESSAGE,
            severity="recoverable",
            details={"errors": errors},
        )
    return _internal("unexpected error in tool call", err)
