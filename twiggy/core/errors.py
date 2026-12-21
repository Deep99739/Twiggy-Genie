from typing import Any

from twiggy.core.types import ErrorCode, Severity


class DomainError(Exception):
    """A business-rule failure that is reported to the caller as an error envelope.

    `persist=True` tells the caller to commit, not roll back, before reporting the
    error, so that state recorded on the way to the failure is kept.
    """

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        severity: Severity = "recoverable",
        details: dict[str, Any] | None = None,
        persist: bool = False,
    ) -> None:
        super().__init__(message)
        self.code: ErrorCode = code
        self.message = message
        self.severity: Severity = severity
        self.details = details
        self.persist = persist
