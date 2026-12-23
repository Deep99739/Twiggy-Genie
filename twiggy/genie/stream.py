"""The chat stream's wire format and the parts a turn is stored as.

`POST /api/chat` answers `text/event-stream`. Each event is one line, `data: <json>`, then a
blank line, and carries a `type`:

    text        delta                              a piece of the reply
    retract                                        drop the text since the last other event:
                                                   the model broke off, and answers again
    tool_start  id, name, input                    a tool call begins
    tool_end    id, name, ok, result, ms           it ended; `result` is the tool's envelope
    clarify     question, chips                    Genie asked one question (and stops); the
                                                   question also comes as `text`, so show
                                                   the chips from here, not the question.
                                                   No chips: the server's own question
                                                   ("What would you like to change?").
    preview     stage, preview[, limit]            a priced cart to confirm; stage "confirm"
                                                   or "confirm_again" (above ₹2,000 or budget),
                                                   which adds `limit`: {reasons, budget}, the
                                                   server's reasons at placement
    order       order                              the order the server just placed
    notice      code, content                      something the user should know
    usage       model, input_tokens, output_tokens, cached_input_tokens, model_calls,
                tool_calls (names, in order), ms, ttft_ms
    error       message                            generic, with the turn's reference; details
                                                   stay in the server log
    speech      text                               only when the request said `"voice": true`:
                                                   what to say aloud (twiggy.genie.speech),
                                                   once, just before `done`
    done                                           always the last event

A turn is stored as its events folded by `fold_parts`: consecutive `text` deltas become one
`{"type": "text", "text": ...}` part, a `retract` removes the text just before it, and `done`
and `speech` are dropped (speech is derived from the stored parts, so it is never stored). The
next turn reads these parts (the clarify, preview and tool results), so they are server data:
the browser never sends them.
"""

import json
from typing import Any

TEXT = "text"
RETRACT = "retract"
DONE = "done"
SPEECH = "speech"


def sse(event: dict[str, Any]) -> bytes:
    """One server-sent event. JSON escapes newlines, so the data is always one line."""
    data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
    return f"data: {data}\n\n".encode()


def fold_parts(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The stored form of a turn's events: text deltas merged, `done` and `speech` dropped."""
    parts: list[dict[str, Any]] = []
    for event in events:
        kind = event.get("type")
        if kind in {DONE, SPEECH}:
            continue
        if kind == RETRACT:
            if parts and parts[-1].get("type") == TEXT:
                parts.pop()
            continue
        if kind == TEXT:
            if parts and parts[-1].get("type") == TEXT:
                parts[-1] = {"type": TEXT, "text": parts[-1]["text"] + event["delta"]}
            else:
                parts.append({"type": TEXT, "text": event["delta"]})
            continue
        parts.append(dict(event))
    return parts


def as_events(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The events that fold back into `parts`: a stored reply, told again."""
    return [text(p["text"]) if p.get("type") == TEXT else p for p in parts]


# --- event builders: one place that knows each event's fields -------------------------------


def text(delta: str) -> dict[str, Any]:
    return {"type": TEXT, "delta": delta}


def retract() -> dict[str, Any]:
    return {"type": RETRACT}


def tool_start(call_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return {"type": "tool_start", "id": call_id, "name": name, "input": args}


def tool_end(call_id: str, name: str, result: dict[str, Any], ms: int) -> dict[str, Any]:
    ok = result.get("ok") is True
    return {"type": "tool_end", "id": call_id, "name": name, "ok": ok, "result": result, "ms": ms}


def clarify(question: str, chips: list[str]) -> dict[str, Any]:
    return {"type": "clarify", "question": question, "chips": chips}


def preview(
    stage: str, data: dict[str, Any], *, limit: dict[str, Any] | None = None
) -> dict[str, Any]:
    event: dict[str, Any] = {"type": "preview", "stage": stage, "preview": data}
    if limit is not None:
        event["limit"] = limit
    return event


def order(data: dict[str, Any]) -> dict[str, Any]:
    return {"type": "order", "order": data}


def notice(code: str, content: str) -> dict[str, Any]:
    return {"type": "notice", "code": code, "content": content}


def error(message: str) -> dict[str, Any]:
    return {"type": "error", "message": message}


def speech(spoken: str) -> dict[str, Any]:
    return {"type": SPEECH, "text": spoken}


def done() -> dict[str, Any]:
    return {"type": DONE}
