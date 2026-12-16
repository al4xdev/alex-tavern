"""Historian unit through the actual runtime model service and a scripted HTTP transport.

Mechanics of Source `summarize` (summarizer.py 112..152) as observed by S17: wire request,
dash normalization, single completion notice, and rejection (not coercion) of a response
without a string `story_summary`. No real provider, credentials or data are involved.
"""

import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from test_llm_exchange_connections import Bytes
from test_runtime_binding_connections import Store, runtime_for

from backend_logic.llm.call.contracts import CallError, Output
from backend_logic.llm.request.contracts import JsonObject
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.roles.historian.prompt.contracts import Event
from backend_logic.roles.historian.prompt.contracts import Input as PromptInput
from backend_logic.roles.historian.summary.contracts import Input, ModelCall, SummaryError
from backend_logic.roles.historian.summary.run import run
from backend_logic.runtime.application.capture.run import run as capture
from backend_logic.runtime.application.contracts import RuntimeState
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.runtime.model.run import run as model
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId

ANA = ActorId("C1")
REFERENCES = References(((ANA, "Ana"),), (ANA,))
DASHES = (
    "Do not use Unicode em dash (U+2014) or en dash (U+2013) anywhere in your writing; "
    "use commas, periods, or parentheses instead."
)


def initial(max_tokens: int = 300) -> Input:
    events = (Event(1, ANA, "speech", "Hello.", None),)
    return Input(
        PromptInput("", "", REFERENCES, events),
        SessionId("binding-session"),
        7,
        TokenCount(max_tokens),
    )


def reply(content: str) -> httpx.Response:
    body: JsonValue = {"choices": [{"message": {"content": content}}]}
    return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))


def summary(text: str) -> httpx.Response:
    return reply(json.dumps({"story_summary": text}, ensure_ascii=False))


def caller(runtime: RuntimeState, sleeps: list[float], *, schemaless: bool = False) -> ModelCall:
    binding = capture(runtime)

    async def sleep(delay: float) -> None:
        sleeps.append(delay)

    async def call(request: ModelInput) -> Output:
        if schemaless:
            # Simulates a boundary that admitted any object: the role must still check.
            request = replace(request, request=replace(request.request, response=JsonObject()))
        return await model(request, binding=binding, sleep=sleep)

    return call


async def test_actual_wire_request_and_returned_summary(tmp_path: Path) -> None:
    received: list[httpx.Request] = []

    def handle(item: httpx.Request) -> httpx.Response:
        received.append(item)
        return summary("The tavern opens.")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        done: list[str] = []
        result = await run(initial(), call=caller(runtime, []), completed=done.append)
    assert result == "The tavern opens." and done == ["summarizer:world"]
    assert len(received) == 1
    body = json.loads(received[0].content)
    assert list(body) == [
        "model",
        "messages",
        "max_tokens",
        "stream",
        "cache_prompt",
        "response_format",
    ]
    assert body["max_tokens"] == 300 and body["stream"] is False
    system, user = body["messages"]
    assert system["role"] == "system" and user["role"] == "user"
    assert system["content"].startswith("You are a Historian distilling the story so far")
    assert system["content"].endswith("\n- " + DASHES)
    assert "SPEAKER=Ana: Hello." in user["content"] and "C1" not in user["content"]
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "summarizer_output",
            "schema": {
                "type": "object",
                "properties": {"story_summary": {"type": "string"}},
                "required": ["story_summary"],
                "additionalProperties": False,
            },
        },
    }


@pytest.mark.parametrize(
    ("generated", "expected"),
    [
        ("a \u2014 b", "a, b"),
        ("a\u2014b", "a, b"),
        ("a \u2013 b", "a-b"),
        ("a\u2013b", "a-b"),
    ],
)
async def test_actual_dash_normalization(tmp_path: Path, generated: str, expected: str) -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: summary(generated))
    ) as client:
        runtime = runtime_for(Store(tmp_path), client)
        assert await run(initial(), call=caller(runtime, [])) == expected


@pytest.mark.parametrize(
    "content", ["{}", '{"story_summary": 5}', '{"story_summary": null}', "not json"]
)
async def test_invalid_response_fails_after_three_attempts_without_notice(
    tmp_path: Path, content: str
) -> None:
    # The Source's `.get(..., old summary)` and `str(...)` fallbacks were unreachable.
    sleeps: list[float] = []
    received: list[httpx.Request] = []

    def handle(item: httpx.Request) -> httpx.Response:
        received.append(item)
        return reply(content)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        done: list[str] = []
        with pytest.raises(CallError):
            await run(initial(), call=caller(runtime, sleeps), completed=done.append)
    assert len(received) == 3 and sleeps == [0.5, 1.0] and done == []


async def test_http_400_fails_after_one_attempt_without_notice(tmp_path: Path) -> None:
    received: list[httpx.Request] = []

    def handle(item: httpx.Request) -> httpx.Response:
        received.append(item)
        return httpx.Response(400, stream=Bytes(b"bad"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        done: list[str] = []
        with pytest.raises(CallError):
            await run(initial(), call=caller(runtime, []), completed=done.append)
    assert len(received) == 1 and done == []


@pytest.mark.parametrize("content", ["{}", '{"story_summary": 5}', "[]", '"text"'])
async def test_role_rejects_admitted_content_without_a_string_summary(
    tmp_path: Path, content: str
) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: reply(content))) as client:
        runtime = runtime_for(Store(tmp_path), client)
        done: list[str] = []
        with pytest.raises((SummaryError, CallError)):
            await run(initial(), call=caller(runtime, [], schemaless=True), completed=done.append)
    assert done == []


async def test_schemaless_boundary_reaches_the_role_check(tmp_path: Path) -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: reply('{"story_summary": 5}'))
    ) as client:
        runtime = runtime_for(Store(tmp_path), client)
        with pytest.raises(SummaryError):
            await run(initial(), call=caller(runtime, [], schemaless=True))


async def test_unknown_author_fails_before_any_request(tmp_path: Path) -> None:
    def forbidden(_: httpx.Request) -> httpx.Response:
        raise AssertionError("no request may be sent")

    changed = initial()
    events = (Event(1, ActorId("C9"), "speech", "Who goes there?", None),)
    changed = replace(changed, prompt=replace(changed.prompt, events=events))
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        with pytest.raises(ValueError, match="Unknown canonical actor reference"):
            await run(changed, call=caller(runtime, []))


async def test_no_public_event_keeps_the_summary_without_a_call() -> None:
    # A whisper and a thought are evicted: nothing public survives selection.
    events = (
        Event(2, ANA, "speech", "Meet me at dawn.", (ActorId("C2"),)),
        Event(2, ANA, "thought", "He suspects nothing.", None),
    )
    calls: list[ModelInput] = []
    notices: list[str] = []

    async def call(request: ModelInput) -> Output:
        calls.append(request)
        raise AssertionError("the Historian must not be called without public events")

    result = await run(
        Input(
            PromptInput("The tavern opened.", "", REFERENCES, events),
            SessionId("quiet-session"),
            3,
            TokenCount(300),
        ),
        call=call,
        completed=notices.append,
    )

    assert result == "The tavern opened."
    assert calls == []
    assert notices == []
