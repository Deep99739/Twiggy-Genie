"""The chat stream's wire format and the parts a turn is stored as.

`POST /api/chat` answers `text/event-stream`. Each event is one line, `data: <json>`, then a
blank line, and carries a `type`:

    text        delta                              a piece of the reply
    tool_start  id, name, input                    a tool call begins
    tool_end    id, name, ok, result, ms           it ended; `result` is the tool's envelope
    clarify     question, chips                    Genie asked one question (and stops); the
                                                   question also comes as `text`, so show
                                                   the chips from here, not the question.
                                                   No chips: the server's own question
                                                   ("What would you like to change?").
    preview     stage, preview                     a priced cart to confirm; stage "confirm"
                                                   or "confirm_again" (above ₹2,000 or budget)
    order       order                              the order the server just placed
    notice      code, content                      something the user should know
    usage       model, input_tokens, output_tokens, cached_input_tokens, model_calls,
                tool_calls (names, in order), ms, ttft_ms
    error       message                            generic; details stay in the server log
    done                                           always the last event

A turn is stored as its events folded by `fold_parts`: consecutive `text` deltas become one
`{"type": "text", "text": ...}` part and `done` is dropped. The next turn reads these parts
(the clarify, preview and tool results), so they are server data: the browser never sends
them.
"""

import json
from typing import Any

TEXT = "text"
DONE = "done"


def sse(event: dict[str, Any]) -> bytes:
    """One server-sent event. JSON escapes newlines, so the data is always one line."""
    data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
    return f"data: {data}\n\n".encode()


def fold_parts(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The stored form of a turn's events: text deltas merged, `done` dropped."""
    parts: list[dict[str, Any]] = []
    for event in events:
        kind = event.get("type")
        if kind == DONE:
            continue
        if kind == TEXT:
            if parts and parts[-1].get("type") == TEXT:
                parts[-1] = {"type": TEXT, "text": parts[-1]["text"] + event["delta"]}
            else:
                parts.append({"type": TEXT, "text": event["delta"]})
            continue
        parts.append(dict(event))
    return parts


# --- event builders: one place that knows each event's fields -------------------------------


def text(delta: str) -> dict[str, Any]:
    return {"type": TEXT, "delta": delta}


def tool_start(call_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return {"type": "tool_start", "id": call_id, "name": name, "input": args}


def tool_end(call_id: str, name: str, result: dict[str, Any], ms: int) -> dict[str, Any]:
    ok = result.get("ok") is True
    return {"type": "tool_end", "id": call_id, "name": name, "ok": ok, "result": result, "ms": ms}


def clarify(question: str, chips: list[str]) -> dict[str, Any]:
    return {"type": "clarify", "question": question, "chips": chips}


def preview(stage: str, data: dict[str, Any]) -> dict[str, Any]:
    return {"type": "preview", "stage": stage, "preview": data}


def order(data: dict[str, Any]) -> dict[str, Any]:
    return {"type": "order", "order": data}


def notice(code: str, content: str) -> dict[str, Any]:
    return {"type": "notice", "code": code, "content": content}


def error(message: str) -> dict[str, Any]:
    return {"type": "error", "message": message}


def done() -> dict[str, Any]:
    return {"type": DONE}
