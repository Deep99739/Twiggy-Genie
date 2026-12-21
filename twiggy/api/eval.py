"""POST /api/eval/token: the public endpoint graders use to get an MCP bearer token."""

import json
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from twiggy.api.deps import BodyTooLarge, ClientIpDep, ClockDep, SessionDep, read_body
from twiggy.core.constants import EVAL_TOKEN_RATE_PER_MINUTE
from twiggy.core.errors import DomainError
from twiggy.core.ratelimit import hit_rate_limit, retry_after_seconds
from twiggy.core.users import create_eval_user

router = APIRouter()


def _error(
    status: int, code: str, message: str, headers: dict[str, str] | None = None, **extra: Any
) -> JSONResponse:
    body = {"error": {"code": code, "message": message, **extra}}
    return JSONResponse(body, status_code=status, headers=headers)


@router.post("/api/eval/token")
async def eval_token(
    request: Request, session: SessionDep, clock: ClockDep, ip: ClientIpDep
) -> JSONResponse:
    now = clock()
    limited = await hit_rate_limit(session, f"eval_token:{ip}", EVAL_TOKEN_RATE_PER_MINUTE, now)
    # Keep the count even if this request then fails validation.
    await session.commit()
    if limited:
        return _error(
            429,
            "rate_limited",
            "Too many token requests; retry later.",
            headers={"Retry-After": str(retry_after_seconds(now))},
        )

    try:
        body = await read_body(request)
    except BodyTooLarge:
        return _error(413, "invalid_input", "Request body too large.")
    try:
        raw = json.loads(body) if body.strip() else {}
    except (ValueError, RecursionError):  # RecursionError: absurdly deep nesting
        raw = None
    if not isinstance(raw, dict):
        return _error(400, "invalid_input", "The request body must be a JSON object.")

    try:
        user = await create_eval_user(session, raw, now)
    except DomainError as e:
        if e.code != "invalid_input":
            raise
        await session.rollback()
        return _error(422, e.code, e.message, details=e.details or {})
    await session.commit()
    return JSONResponse(
        {
            "token": user.token,
            "user_id": user.user_id,
            "profile": user.profile.model_dump(mode="json"),
            "warnings": user.warnings,
        }
    )
