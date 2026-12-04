"""A model server that goes away while it answers (suveryn-tracker#92): every way is the model being down
(``BackendError``), and half an answer is never handed on as a whole one.

A real server on a loopback socket, because the ways differ in what the connection does: a stand-in transport
can't close a socket halfway through a body or reset it.
"""

import asyncio
import json
import socket
import struct

import pytest
from suveryn_harness import BackendError, ChatMessage, ChatRequest, LlamaServerClient, LLMSettings, UsageRecord

REQ = ChatRequest(messages=[ChatMessage(role="user", content="What is the price?")])
HEAD = b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n"
END = b"0\r\n\r\n"  # the body's proper end


def piece(event: dict | str) -> bytes:
    data = f"data: {event if isinstance(event, str) else json.dumps(event)}\n\n".encode()
    return f"{len(data):x}\r\n".encode() + data + b"\r\n"


WORD = piece({"choices": [{"delta": {"content": "The price "}, "finish_reason": None}]})
FINISH = piece({"choices": [{"delta": {}, "finish_reason": "stop"}]})
DONE = piece("[DONE]")


def reset(writer: asyncio.StreamWriter) -> None:
    """Close as a killed process's socket closes with data unread: a reset, not a goodbye."""
    writer.get_extra_info("socket").setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    writer.close()


# What the server does with each request for an answer, in turn: bytes to send, then how the connection goes.
WAYS = {
    "connection dropped": [(HEAD + WORD, "close")],
    "connection reset": [(HEAD + WORD, "reset")],
    "ended early": [(HEAD + WORD + END, "keep")],  # the body ends properly; the model never said it had finished
    "ended early, nothing said": [(HEAD + END, "keep")],
    "gone before the first word": [(HEAD, "close")],
    "a dead kept connection": [(HEAD + WORD + FINISH + DONE + END, "reset"), None],  # None: the server is gone
}


async def asked(way: str, whole: bool = False, used: list | None = None) -> list:
    """Ask once per step of ``way``; what each gave: the text received, then ``BackendError`` or ``None``. With
    ``used``, the token counts recorded for the person who asked are added to it."""
    steps = list(WAYS[way])

    async def record(r: UsageRecord) -> None:
        used.append(r)

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                head = await reader.readuntil(b"\r\n\r\n")
                [length] = [int(line.split(b":")[1]) for line in head.split(b"\r\n") if line.lower().startswith(b"content-length")] or [0]
                await reader.readexactly(length)
                if b"/v1/chat/completions" not in head:
                    body = json.dumps({"data": [{"id": "model.gguf"}]}).encode()
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
                    await writer.drain()
                    continue
                send, then = steps.pop(0)
                writer.write(send)
                await writer.drain()
                await asyncio.sleep(0.05)  # the client reads what was sent before the connection goes
                if then == "close":
                    return writer.close()
                if then == "reset":
                    return reset(writer)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    llm = LlamaServerClient(LLMSettings(base_url=f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"),
                            on_usage=record if used is not None else None)
    out = []
    try:
        for step in WAYS[way]:
            if step is None:
                server.close()
                await server.wait_closed()
                await asyncio.sleep(0.1)
            text, failed = "", None
            try:
                if whole:
                    text = (await llm.complete(REQ)).answer
                else:
                    async for chunk in llm.stream(REQ, user="user-a" if used is not None else None):
                        text += chunk.text
            except BackendError as e:
                failed = e
            out.append((text, failed))
    finally:
        await llm.aclose()
        server.close()
    return out


@pytest.mark.parametrize("way", sorted(WAYS))
def test_a_model_server_that_goes_is_the_model_being_down(way):
    *before, (text, failed) = asyncio.run(asyncio.wait_for(asked(way), 20))
    assert isinstance(failed, BackendError), f"{way}: ended as an answer, {text!r}"
    assert "price" not in str(failed)  # what failed, never what the model wrote
    assert all(gone is None for _, gone in before)  # the answers before the server went were whole


@pytest.mark.parametrize("way", ["ended early", "connection dropped"])
def test_a_whole_answer_is_never_half_an_answer(way):
    """A playbook's reading asks for the answer whole (``complete``): the same."""
    [(text, failed)] = asyncio.run(asyncio.wait_for(asked(way, whole=True), 20))
    assert isinstance(failed, BackendError) and text == ""


@pytest.mark.parametrize("ending", [FINISH + DONE, FINISH, DONE], ids=["both", "the finish reason alone", "[DONE] alone"])
def test_either_sign_that_the_model_finished_makes_an_answer(ending, monkeypatch):
    monkeypatch.setitem(WAYS, "finished", [(HEAD + WORD + ending + END, "keep")])
    assert asyncio.run(asyncio.wait_for(asked("finished"), 20)) == [("The price ", None)]


def test_what_the_model_wrote_before_it_went_is_still_counted():
    """The words were generated for this person, whether or not an answer came of them."""
    used: list[UsageRecord] = []
    [(_, failed)] = asyncio.run(asyncio.wait_for(asked("ended early", used=used), 20))
    assert isinstance(failed, BackendError)
    assert [(r.user, r.completion_tokens) for r in used] == [("user-a", 1)]  # one piece received; the prompt isn't known
