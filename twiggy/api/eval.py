"""POST /api/eval/token: the public endpoint graders use to get an MCP bearer token."""

import json
import math
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from twiggy.api.deps import ClientIpDep, ClockDep, SessionDep
from twiggy.core.constants import EVAL_TOKEN_RATE_PER_MINUTE
from twiggy.core.errors import DomainError
from twiggy.core.ratelimit import WINDOW, hit_rate_limit, window_start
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
        retry_after = max(1, math.ceil((window_start(now) + WINDOW - now).total_seconds()))
        return _error(
            429,
            "rate_limited",
            "Too many token requests; retry later.",
            headers={"Retry-After": str(retry_after)},
        )

    body = await request.body()
    try:
        raw = json.loads(body) if body.strip() else {}
    except ValueError:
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
