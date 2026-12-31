"""The model has only the tools a decision names (the handbook, 26 December 2026; suveryn-tracker#412, #414, #403):
today a calculator, offered with a question about documents and nothing else. A call to anything else is never read.

A model that is fooled can then write wrong text and ask for a sum, and nothing else. A change that gives it another
tool fails here, and is decided first, not found afterwards.
"""

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from suveryn_harness import ChatMessage, ChatRequest, ChatService, Citation, Done, EmptyAnswer, LlamaServerClient, LLMSettings, SourceRef
from suveryn_harness.service import MAX_ROUNDS
from suveryn_harness.tools import TOOLS
from suveryn_harness.values import decimal_style
from test_thinking import called, streamed

FICTIONAL = Path(__file__).parent / "fixtures" / "models.json"

THINKS = "thinker-12b"  # the tests' fictional manifest
# What an OpenAI-compatible request offers tools with, today's fields and the older ones.
TOOL_FIELDS = {"tools", "tool_choice", "parallel_tool_calls", "functions", "function_call"}
ASK = [ChatMessage(role="user", content="Wat is de prijs van het goed?")]


@pytest.mark.parametrize("req", [
    ChatRequest(messages=ASK),                                             # a plain answer
    ChatRequest(messages=ASK, thinking=True),                              # thought first
    ChatRequest(messages=ASK, json_schema={"type": "object", "properties": {"price": {"type": "string"}}}),  # a playbook's read
], ids=["plain", "thinking", "playbook read"])
def test_no_other_request_to_a_model_offers_it_a_tool(req):
    payload = LlamaServerClient(LLMSettings(base_url="http://llm"))._payload(req)
    assert not TOOL_FIELDS & payload.keys()
    assert all(set(m) == {"role", "content"} and m["role"] in ("system", "user", "assistant") for m in payload["messages"])


def test_a_tool_call_in_a_reply_to_a_request_that_offered_none_is_never_read():
    """A model server that sends a tool call (as llama-server does when a chat template makes one of the model's
    words): the client takes the text and nothing else."""
    call = {"index": 0, "id": "call_1", "type": "function", "function": {"name": "send_mail", "arguments": "{\"to\": \"x\"}"}}
    events = [{"choices": [{"delta": {"content": "The price is in article 3."}, "finish_reason": None}]},
              {"choices": [{"delta": {"tool_calls": [call]}, "finish_reason": None}]},
              {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path in ("/models", "/v1/models"):
            return httpx.Response(404 if request.url.path == "/models" else 200, json={"data": [{"id": "model.gguf"}]})
        body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
        return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})

    async def go():
        llm = LlamaServerClient(LLMSettings(base_url="http://llm"), transport=httpx.MockTransport(handler))
        try:
            return await llm.complete(ChatRequest(messages=ASK))
        finally:
            await llm.aclose()

    response = asyncio.run(go())
    assert response.answer == "The price is in article 3." and response.reasoning == ""
    assert "send_mail" not in response.model_dump_json()


def test_the_list_of_tools_is_the_calculator_alone():
    """Another tool needs a decision of the founder's first (one per tool)."""
    assert [t["function"]["name"] for t in TOOLS] == ["calculate"]
    assert TOOLS[0]["function"]["parameters"]["properties"].keys() == {"expression"}


PASSAGE = "De koopprijs is EUR 1.500,00. Het voorschot is 4.210 euro en de kosten zijn 2.250,75 euro."


def answered(replies: list, passage: str = PASSAGE, stream: bool = True, prompt: int = 1000, **over):
    """The answer to a question about a document whose model gives ``replies`` in turn; what it was sent each time."""
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path in ("/models", "/v1/models"):
            return httpx.Response(200, json={"data": [{"id": "q"}]})
        if request.url.path.endswith("/input_tokens"):  # the server's count: the prompt, and the turns after it
            return httpx.Response(200, json={"input_tokens": prompt + sum(100 if m["role"] == "tool" else 50 * m["content"].count("previous answer") for m in json.loads(request.content)["messages"])})
        sent.append(json.loads(request.content))
        return replies[min(len(sent), len(replies)) - 1]

    async def retriever(question, ids, k, owner, case_id, max_chars=None):
        return [(Citation(text=passage, source=SourceRef(document_id="d1", page=1, decimals=decimal_style(passage))), "deed.pdf")], True

    async def run():
        chat = ChatService(LlamaServerClient(LLMSettings(base_url="http://llm", default_model="q"), transport=httpx.MockTransport(handler)), retriever)
        req = ChatRequest(messages=ASK, document_ids=["d1"], **over)
        if not stream:
            return await chat.answer(req, "alice")
        events = [e async for e in chat.answer_stream(req, "alice")]
        assert isinstance(events[-1], Done)
        return events[-1].response

    return asyncio.run(run()), sent


@pytest.mark.parametrize("stream", [True, False])
def test_the_model_asks_the_calculator_and_answers_from_its_result(stream):
    r, sent = answered([called("calculate", expression="1.500,00 + 2.250,75"),
                        streamed("Samen 1.500,00 + 2.250,75 = 3.750,75 euro.")], stream=stream)
    assert r.answer == "Samen 1.500,00 + 2.250,75 = 3.750,75 [1] euro." and r.warnings == [] and not r.asked_again
    assert [(c.expression, c.result) for c in r.calculations] == [("1.500,00 + 2.250,75", "3.750,75")]
    assert sent[0]["tools"] == TOOLS and sent[0]["tool_choice"] == "auto" and "calculate tool" in sent[0]["messages"][0]["content"]
    call, result = sent[1]["messages"][-2:]
    assert call["role"] == "assistant" and call["tool_calls"][0]["function"]["name"] == "calculate"
    assert result == {"role": "tool", "tool_call_id": call["tool_calls"][0]["id"], "name": "calculate",
                      "content": "1.500,00 + 2.250,75 = 3.750,75"}
    assert len(result["tool_call_id"]) == 9 and result["tool_call_id"].isalnum()  # Mistral's chat template refuses the server's own, longer id


def held(expression: str):
    """The turn in which the model has to begin with a calculation: its text is the call's arguments."""
    return streamed(json.dumps({"expression": expression}))


@pytest.mark.parametrize("cut", ['{"expression": "1.500,00 + ', "", "[]"])
def test_a_first_calculation_that_cant_be_read_is_answered_and_never_shown(cut):
    right = streamed("Het voorschot is 1.500,00 euro [1].")
    r, sent = answered([streamed("Samen 3.750,99 euro [1]."), streamed(cut), right])
    assert len(sent) == 3 and "Not calculated" in sent[2]["messages"][-1]["content"]
    assert r.answer == "Het voorschot is 1.500,00 euro [1]." and r.calculations == []


@pytest.mark.parametrize("stream", [True, False])
def test_a_model_that_did_the_sum_itself_has_to_begin_with_a_calculation(stream):
    """Mistral worked out small sums itself, and again when it was only told not to."""
    own = streamed("Samen is dat 3.750,75 euro [1].")
    r, sent = answered([own, held("1.500,00 + 2.250,75"), streamed("Samen is dat 3.750,75 euro [1].")], stream=stream)
    assert [q["tool_choice"] for q in sent] == ["auto", "none", "auto"] and ["response_format" in q for q in sent] == [False, True, False]
    assert sent[1]["response_format"]["json_schema"]["schema"] == TOOLS[0]["function"]["parameters"]
    call, result = sent[2]["messages"][-2:]
    assert call["content"] == "" and call["tool_calls"][0]["function"]["name"] == "calculate" and result["content"].endswith("= 3.750,75")
    assert r.asked_again and r.calculations[0].result == "3.750,75" and r.warnings == []


def test_the_calculators_answer_is_kept_over_the_models_own_though_one_figure_is_left_to_check():
    """A surface with its own 0,5, or a square worked out on the way: the result is the server's now, and what is left is still said."""
    own, half = streamed("Dat is 0,5 maal het totaal: 1.875,38 euro [1]."), "Dat is 0,5 maal het totaal: 1.875,38 euro [1]."
    r, _ = answered([own, held("(1.500,00 + 2.250,75) / 2"), streamed(half)])
    assert r.asked_again and r.calculations[0].result == "1.875,38" and r.unverified_figures == ["0,5"]
    # more left to check than before: the first stands
    r, _ = answered([own, held("(1.500,00 + 2.250,75) / 2"), streamed(half + " Of 1.234,56, 1.345,67 en 1.456,78.")])
    assert r.asked_again and r.calculations == [] and r.unverified_figures == ["0,5", "1.875,38"]


def test_a_second_answer_that_leaves_out_a_result_beside_the_one_asked_for_is_kept():
    """The model worked out the monthly payment too, on its way to what was asked: that is no reason to go back to its own sum."""
    own = streamed("Samen is dat 3.750,99 euro [1].")
    r, _ = answered([own, held("2.250,75 - 1.500,00"), called("calculate", expression="1.500,00 + 2.250,75"),
                     streamed("Samen is dat 3.750,75 euro [1].")], max_tokens=2000)
    assert r.answer == "Samen is dat 3.750,75 euro [1].\n\n2.250,75 - 1.500,00 = 750,75" and r.warnings == []
    # none of its results given: the first stands
    r, _ = answered([own, held("2.250,75 - 1.500,00"), streamed("Het voorschot is 1.500,00 euro [1].")])
    assert r.unverified_figures == ["3.750,99"]


@pytest.mark.parametrize("second, answer", [
    ("Elk is dat 1.875,38 euro [1].", "Elk is dat 1.875,38 euro [1].\n\n1.500,00 + 2.250,75 = 3.750,75"),   # the total it leaves out is added
    ("Samen 3.750,75 euro, elk 1.875,38 euro [1].", "Samen 3.750,75 euro, elk 1.875,38 euro [1]."),         # and it isn't unknown when it is given
])
def test_a_second_try_keeps_what_the_first_calculated(second, answer):
    r, _ = answered([called("calculate", expression="1.500,00 + 2.250,75"), streamed("Samen 3.750,75 euro, of 1.875,99 elk [1]."),
                     held("(1.500,00 + 2.250,75) / 2"), streamed(second)], max_tokens=2000)
    assert r.answer == answer and r.unverified_figures == [] and {c.result for c in r.calculations} == {"1.875,38", "3.750,75"}


def test_a_date_the_model_worked_out_is_the_calculators_too():
    passage = "De akte is van 12 maart 2026. De betaling volgt binnen 30 dagen."
    r, sent = answered([streamed("Uiterlijk op 12 april 2026 [1]."), held("'12 maart 2026' + 30"),
                        streamed("Uiterlijk op 11/04/2026 [1].")], passage)
    assert sent[1]["tool_choice"] == "none" and "12 april 2026" in sent[1]["messages"][-1]["content"]
    assert r.answer == "Uiterlijk op 11/04/2026 [1]." and r.calculations[0].result == "11/04/2026"
    # a date the passage holds is nobody's calculation
    r, sent = answered([streamed("De akte is van 12 maart 2026 [1].")], passage)
    assert len(sent) == 1 and not r.asked_again


def test_the_model_is_reminded_of_the_calculator_right_before_the_question_only_where_it_has_it():
    from suveryn_harness.grounding import CALCULATE_IT, CITE_AGAIN
    _, sent = answered([streamed("Dat is 1.500,00 [1].")])
    last = sent[0]["messages"][-1]["content"]
    assert 0 < last.index(CALCULATE_IT) < last.index(CITE_AGAIN)


SUM = ("1.500,00 + 2.250,75", "1.500,00 + 2.250,75 = 3.750,75")


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("expression, wrong, said", [
    ("1.500,00 + 2.250,75", "Samen 3.705,75 euro [1].", ["3.705,75"]),
    ("400 + 600", "Samen 1100 aandelen [1].", ["1100"]),           # a short number, which is not checked otherwise
    ("1.500,00 + 2.250,75", "Samen 2.250,75 euro [1].", []),        # another figure of the passage: nothing to underline
])
def test_a_result_the_model_copies_wrong_is_asked_again_and_the_servers_is_in_the_answer(expression, wrong, said, stream):
    passage = PASSAGE + " Er zijn 400 aandelen A en 600 aandelen B."
    turn = lambda text: [called("calculate", expression=expression), streamed(text)]  # noqa: E731
    r, sent = answered([*turn(wrong), *turn(wrong)], passage, stream)
    made = f"{r.calculations[0].expression} = {r.calculations[0].result}"
    assert r.asked_again and r.answer == f"{wrong}\n\n{made}" and r.unverified_figures == said
    right = f"Samen {made} [1]."
    r, sent = answered([*turn(wrong), *turn(right)], passage, stream)
    assert r.asked_again and r.answer == right and r.warnings == []


@pytest.mark.parametrize("wrong", ["Samen 1100 aandelen [1].", "Samen 1.500,00 euro [1]."], ids=["short", "a passage's figure"])
def test_a_second_answer_that_doesnt_call_the_calculator_is_held_to_what_was_calculated(wrong):
    """A review's find: judged on its own calculations only, a second wrong answer without any won, and the result was lost."""
    passage = PASSAGE + " Er zijn 400 aandelen A en 600 aandelen B."
    r, sent = answered([called("calculate", expression="400 + 600"), streamed(wrong), streamed(wrong)], passage)
    assert len(sent) == 3 and r.answer == f"{wrong}\n\n400 + 600 = 1000"
    r, sent = answered([called("calculate", expression="400 + 600"), streamed(wrong), streamed("Samen 1000 aandelen [1].")], passage)
    assert r.answer == "Samen 1000 aandelen [1]." and r.calculations[0].result == "1000" and r.warnings == []


def test_a_second_answer_that_calculates_better_wins():
    """The first try made the wrong calculation; the second isn't held to it."""
    passage = PASSAGE + " Er zijn 400 aandelen A en 600 aandelen B."
    r, _ = answered([called("calculate", expression="400 + 600"), streamed("Het verschil is 300 [1]."),
                     called("calculate", expression="600 - 400"), streamed("Het verschil is 600 - 400 = 200 [1].")], passage)
    assert r.answer == "Het verschil is 600 - 400 = 200 [1]." and [c.result for c in r.calculations] == ["200"] and r.warnings == []


@pytest.mark.parametrize("call", [called("calculate", expression="1 / 0"), called("calculate", amounts=["1"])], ids=["refused", "malformed"])
def test_a_second_answer_whose_call_made_nothing_is_held_to_the_first(call):
    passage = PASSAGE + " Er zijn 400 aandelen A en 600 aandelen B."
    wrong = streamed("Samen 1100 aandelen [1].")
    r, _ = answered([called("calculate", expression="400 + 600"), wrong, call, wrong], passage)
    assert r.answer == "Samen 1100 aandelen [1].\n\n400 + 600 = 1000"


def test_a_step_copied_wrong_is_seen():
    passage = PASSAGE + " Er zijn 400 aandelen A en 600 aandelen B."
    wrong = [called("calculate", expression="400 + 600"), called("calculate", expression="1000 / 2"), streamed("Samen 1100, de helft is 500 [1].")]
    r, _ = answered([*wrong, streamed("Samen 1100, de helft is 500 [1].")], passage, max_tokens=2000)
    assert r.asked_again and r.unverified_figures == ["1100"]


def test_a_calculation_refused_and_made_once_its_input_was_is_kept():
    passage = "Er zijn 250.000 aandelen A en 150.000 aandelen B, aan 12,50 EUR."
    calls = [called("calculate", expression=e) for e in ("400.000 * 2", "250.000 + 150.000", "400.000 * 2")]
    r, _ = answered([*calls, streamed("Het dubbele is 800.000 [1].")], passage, max_tokens=2000)
    assert [(c.expression, bool(c.result)) for c in r.calculations] == [("250.000 + 150.000", True), ("400.000 * 2", True)]


def test_a_calculation_that_couldnt_be_made_is_told_also_when_another_was():
    passage = "Er zijn 4.210 aandelen A en 1.250 aandelen B, en 10 en 5 euro."
    r, _ = answered([called("calculate", expression="4.210 + 1.250"), called("calculate", expression="10 + 5"),
                     streamed("Er zijn 5460 aandelen en 10 + 5 = 15 euro [1].")], passage)
    assert "calc.decimal_separator_unclear" in [w.code for w in r.warnings]


@pytest.mark.parametrize("passage, expression, result", [
    (PASSAGE, "4.210 + 1.500,00", "5.710,00"),
    ("The deposit is EUR 4,210 and the fee EUR 1,500.00.", "4,210 + 1,500.00", "5,710.00"),
    ("Er zijn 4.210 aandelen A en 1.250 aandelen B, voor 12,50 EUR.", "4.210 + 1.250", "5.460"),  # the document's style settles it
    ("Er zijn 4.210 aandelen A en 1.250 aandelen B.", "4.210 + 1.250", None),                        # nothing does: refused
])
def test_the_figures_come_as_written_and_the_server_reads_them(passage, expression, result):
    """Never numbers the model converted: "4.210" and "4,210" are read by the server's own rules."""
    from suveryn_harness.calc import Calculator
    c = Calculator(passage, [(passage, decimal_style(passage))])
    said = c.run(expression)
    assert c.calculations[0].result == result and said.startswith(f"{expression} = {result or '?'}")


def test_a_figure_in_no_passage_is_calculated_and_said():
    r, _ = answered([called("calculate", expression="1.500,00 + 999,99"), streamed("Samen 2.499,99 euro [1].")])
    assert [(w.code, w.params) for w in r.warnings] == [("calc.figure_unverified", {"calculation": 0, "figure": "999,99"})]


def cut_off(arguments: str) -> httpx.Response:
    """A call whose arguments are no JSON: as llama-server sends one when the length runs out in the middle of it."""
    call = {"index": 0, "id": "x", "type": "function", "function": {"name": "calculate", "arguments": arguments}}
    events = [{"choices": [{"delta": {"tool_calls": [call]}, "finish_reason": None}]}, {"choices": [{"delta": {}, "finish_reason": "length"}]}]
    return httpx.Response(200, content="".join(f"data: {json.dumps(e)}\n\n" for e in events).encode(), headers={"content-type": "text/event-stream"})


@pytest.mark.parametrize("reply", [
    called("calculate", amounts=["1", "2"]), called("calculate", expression="1" * 301), called("calculate", expression=3),
    cut_off('{"expression":"1.100,00 + 1.2'), cut_off(""), cut_off("[1]"), cut_off('"1 + 2"')],
    ids=["other arguments", "too long", "not text", "cut off", "empty", "a list", "a text"])
def test_a_call_that_isnt_what_the_tool_declares_calculates_nothing_and_never_breaks_the_answer(reply):
    """What goes back is written anew: the server refuses a request whose tool call holds no JSON object."""
    r, sent = answered([reply, streamed("De koopprijs is EUR 1.500,00 [1].")])
    assert r.calculations == [] and r.answer == "De koopprijs is EUR 1.500,00 [1]."
    call, result = sent[1]["messages"][-2:]
    assert result["content"].startswith("Not calculated:") and json.loads(call["tool_calls"][0]["function"]["arguments"]) == {"expression": ""}


def test_a_call_to_a_tool_that_isnt_on_the_list_is_never_read():
    with pytest.raises(EmptyAnswer):  # as if it had written nothing
        answered([called("send_mail", to="x"), streamed("Verstuurd.")])


def test_a_model_that_keeps_calculating_is_stopped_and_answers():
    calls = [called("calculate", expression=f"1.500,00 + {n},00") for n in range(1, MAX_ROUNDS + 1)]
    r, sent = answered([*calls, streamed("Dat is 1.501,00, 1.502,00, 1.503,00 en 1.504,00 [1].")], max_tokens=2000)
    assert len(sent) == MAX_ROUNDS + 1 and all(b["max_tokens"] < a["max_tokens"] for a, b in zip(sent, sent[1:]))
    # still calling after its last turn: the call is read as a call, never as the answer's text, and what was made is told
    r, sent = answered([called("calculate", expression=SUM[0])], max_tokens=2000)
    assert r.answer == f"{SUM[1]} [1]" and len(sent) == 2 * (MAX_ROUNDS + 1)


def test_an_answer_without_room_after_its_calculations_ends_with_them():
    r, sent = answered([called("calculate", expression=SUM[0])], max_tokens=300)
    assert r.answer == f"{SUM[1]} [1]" and r.finish_reason == "length" and len(sent) == 2  # each ask one turn: no request without room


@pytest.fixture
def pooled(tmp_path, monkeypatch):
    """The first of the tests' models with its pool shared out, as the appliance's are."""
    manifest = json.loads(FICTIONAL.read_text(encoding="utf-8"))
    manifest["models"][0]["llama_server_args"] += " -np 4 -kvu -c 131072 --kv-unified-per-slot 65536"
    (tmp_path / "models.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setenv("SUVERYN_MODELS_MANIFEST", str(tmp_path / "models.json"))


def test_an_answer_is_asked_again_within_a_shared_pool_too(pooled):
    call = called("calculate", expression=SUM[0])
    r, sent = answered([call, streamed("Samen 3.705,75 euro [1]."), streamed(f"Samen {SUM[1]} euro [1].")], model=THINKS)
    assert r.asked_again and len(sent) == 3 and r.warnings == [] and r.answer == f"Samen {SUM[1]} euro [1]."


def test_the_calculators_turns_stay_within_the_room_the_request_reserved(pooled):
    """Counted by the model server: what the calls and results add to the prompt comes off the answer's room."""
    calls = [called("calculate", expression=f"1.500,00 + {n},00") for n in (1, 2)]
    r, sent = answered([*calls, streamed("Dat is 1.501,00 en 1.502,00 [1].")], model=THINKS, max_tokens=1000)
    assert [s["max_tokens"] for s in sent] == [1000, 900, 800] and r.calculations[1].result == "1.502,00"


@pytest.mark.parametrize("stream", [True, False])
def test_a_model_that_thinks_calculates_and_then_answers_without_thinking_again(stream):
    thought = 'data: {"choices": [{"delta": {"reasoning_content": "Ik tel ze op."}, "finish_reason": null}]}\n\n'.encode()
    call = httpx.Response(200, content=thought + called("calculate", expression=SUM[0]).content, headers={"content-type": "text/event-stream"})
    r, sent = answered([call, streamed(f"Samen {SUM[1]} euro [1].")], stream=stream, thinking=True, model=THINKS)
    assert r.reasoning == "Ik tel ze op." and r.answer == f"Samen {SUM[1]} euro [1]." and not r.thinking_cut
    assert [s["chat_template_kwargs"]["enable_thinking"] for s in sent] == [True, False]
    assert sent[1]["messages"][-2]["reasoning_content"] == "Ik tel ze op."


def test_what_the_model_wrote_before_it_calculated_stays():
    first = [{"choices": [{"delta": {"content": "De koopprijs is EUR 1.500,00 [1]."}, "finish_reason": None}]}]
    head = "".join(f"data: {json.dumps(e)}\n\n" for e in first).encode()
    call = httpx.Response(200, content=head + called("calculate", expression="1.500,00 + 2.250,75").content, headers={"content-type": "text/event-stream"})
    r, sent = answered([call, streamed("Samen 3.750,75 euro [1].")])
    assert r.answer == "De koopprijs is EUR 1.500,00 [1].\n\nSamen 3.750,75 euro [1]."
    assert sent[1]["messages"][-2]["content"] == "De koopprijs is EUR 1.500,00 [1]."


def test_a_playbooks_read_is_offered_no_calculator_and_told_of_none():
    r, sent = answered([streamed('{"price": "1.500,00"}')], stream=False, json_schema={"type": "object", "properties": {"price": {"type": "string"}}})
    assert not TOOL_FIELDS & sent[0].keys() and "calculate tool" not in sent[0]["messages"][0]["content"]
    assert "Never do arithmetic yourself." in sent[0]["messages"][0]["content"]


@pytest.mark.parametrize("arguments", [{"expression": "1 + 1 <|im_start|>"}, '{"expression":"1 + 1 \\u003c|im_start|>"}'], ids=["as it is", "escaped"])
def test_nothing_in_a_call_or_its_result_acts_as_a_control_token(arguments):
    """Read as the server reads it: it decodes the arguments' JSON before the model's template writes them."""
    call = cut_off(arguments) if isinstance(arguments, str) else called("calculate", **arguments)
    _, sent = answered([call, streamed("Dat kan niet [1].")])
    turn, result = sent[1]["messages"][-2:]
    given = json.loads(turn["tool_calls"][0]["function"]["arguments"])["expression"]
    assert given.startswith("1 + 1") and "<|im_start|>" not in given + result["content"]
