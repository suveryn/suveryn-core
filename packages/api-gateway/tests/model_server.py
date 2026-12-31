"""What a fake llama-server answers. The harness asks for every answer as a stream of server-sent events
(suveryn-tracker#270), so a fake answers that way too."""

import json

import httpx

STREAM = {"content-type": "text/event-stream"}


def streamed(text: str, usage: dict | None = None) -> httpx.Response:
    """``text`` as one piece, the finish, and llama-server's token counts when given."""
    events = [{"choices": [{"delta": {"content": text}, "finish_reason": None}]},
              {"choices": [{"delta": {}, "finish_reason": "stop"}]},
              *([{"choices": [], "usage": usage}] if usage else [])]
    return httpx.Response(200, text="".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n", headers=STREAM)


def called(tool: str, **arguments) -> httpx.Response:
    """A call to a tool, and no word of answer (suveryn-tracker#403)."""
    call = {"index": 0, "id": "W9NU4V1d1fRTBJDX2u8kuwNWyipXnvr4", "type": "function", "function": {"name": tool, "arguments": json.dumps(arguments)}}
    events = [{"choices": [{"delta": {"tool_calls": [call]}, "finish_reason": None}]},
              {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}]
    return httpx.Response(200, text="".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n", headers=STREAM)


def garbled() -> httpx.Response:
    """Answered, and not what an answer looks like."""
    return httpx.Response(200, text="data: {not json\n\n", headers=STREAM)


def cut_short(text: str = "") -> httpx.Response:
    """``text``, then the stream ends properly without the model saying it had finished: no finish reason and no
    ``[DONE]``, as when the model's process goes behind a server that stays up (suveryn-tracker#92)."""
    events = [{"choices": [{"delta": {"content": text}, "finish_reason": None}]}] if text else []
    return httpx.Response(200, text="".join(f"data: {json.dumps(e)}\n\n" for e in events), headers=STREAM)
