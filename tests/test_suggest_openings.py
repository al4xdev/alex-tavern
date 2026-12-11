"""Scenario-only opening suggestions (`suggest_openings`, S25a 1..10) through real runtime model."""

import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from test_compaction_manual import SID
from test_compaction_restore import Harness
from test_llm_exchange_connections import Bytes
from test_runtime_binding_connections import Sink, Store, runtime_for

from backend_logic.conversation.contracts import BoundaryError
from backend_logic.llm.call.contracts import CallError
from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.roles.director.openings.contracts import AGENT, ModelCall
from backend_logic.runtime.application.capture.run import run as capture
from backend_logic.runtime.application.contracts import RuntimeState
from backend_logic.runtime.config.active.request.contracts import RequestDefaults
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.runtime.model.run import run as model
from backend_logic.sessions.errors import ConversationAlreadyStartedError, SessionNotFoundError
from backend_logic.sessions.openings import run as suggesting_openings
from backend_logic.sessions.openings.contracts import Input as SuggestOpeningsInput
from backend_logic.sessions.presentation.contracts import OpeningSuggestionsPayload
from backend_logic.sessions.presentation.present.opening_suggestions import (
    run as presenting_openings,
)
from backend_logic.sessions.presentation.retry import run as retrying_presentation
from backend_logic.sessions.presentation.retry.contracts import Input as RetryInput
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.sessions.state.history import InputHistory
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind

MOCK_ITEMS: tuple[JsonValue, ...] = (
    {
        "event": "Rain taps \u2014 hard against the shuttered window. ",
        "conversation_hook": "Giving anyone near the hearth reason to speak\u2026 ",
    },
    {
        "event": "A lantern flickers\u2014wind slips under the door\u2026",
        "conversation_hook": "Prompting whoever watches the doorway to remark.",
    },
    {
        "event": "Thunder rolls \u2013 distant across the wet cobblestones...",
        "conversation_hook": "Letting those at the tables notice the storm.",
    },
)

EXPECTED_SUGGESTIONS = [
    (
        "Rain taps, hard against the shuttered window; "
        "Giving anyone near the hearth reason to speak..."
    ),
    (
        "A lantern flickers, wind slips under the door; "
        "Prompting whoever watches the doorway to remark..."
    ),
    (
        "Thunder rolls-distant across the wet cobblestones; "
        "Letting those at the tables notice the storm..."
    ),
]


def _rt_store(tmp_path: Path) -> Store:
    root = tmp_path / "rt"
    root.mkdir(exist_ok=True)
    return Store(root)


def _reply(payload: JsonValue) -> httpx.Response:
    body: JsonValue = {
        "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]
    }
    return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))


def _caller(
    runtime: RuntimeState,
    sleeps: list[float] | None = None,
    *,
    language: str | None = None,
) -> ModelCall:
    binding = capture(runtime)
    if language is not None:
        defaults = RequestDefaults(
            replace(
                binding.defaults,
                application=replace(binding.defaults.application, language=language),
            )
        )
        binding = replace(binding, defaults=defaults)

    async def sleep(delay: float) -> None:
        if sleeps is not None:
            sleeps.append(delay)

    async def call(request: ModelInput) -> CallOutput:
        return await model(request, binding=binding, sleep=sleep)

    return call


def _seed_empty(run: Harness, *, directives: str = "") -> None:
    state = run.seed()
    state.characters = {
        ActorId("C1"): Character(
            Mind("Ana", "guarded and observant", ["SECRET-KNOWLEDGE-C1"], "suspicious"),
            Body("Ana", "plain", "plain"),
        ),
        ActorId("C2"): Character(
            Mind("Bruno", "boisterous and impatient", ["SECRET-KNOWLEDGE-C2"], "restless"),
            Body("Bruno", "plain", "plain"),
        ),
    }
    state.scene.location = "A wooden tavern."
    state.scene.time_of_day = "evening"
    state.scene.physical_facts = {"lighting": "candlelight", "weather": "rain"}
    state.scene.present_characters = [ActorId("C1"), ActorId("C2"), "Player"]
    state.history = InputHistory(compacted_through=0, inputs=[])
    state.narrator_directives = directives
    run.write(state)


async def test_basic_openings_wire_privacy_and_retention(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    _seed_empty(run)
    before_state = run.store.path(f"sessions/{SID}/state.json").read_bytes()
    received: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return _reply({"suggestions": list(MOCK_ITEMS)})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(_rt_store(tmp_path), client)
        result = await suggesting_openings.run(
            SuggestOpeningsInput(SessionId(SID), TokenCount(2048)),
            store=run.store,
            locks=run.locks,
            call=_caller(runtime),
            new_operation_id=lambda: "1" * 32,
        )

    assert result == OpeningSuggestionsPayload(EXPECTED_SUGGESTIONS)
    assert len(received) == 1
    body = json.loads(received[0].content)
    assert body["max_tokens"] == 512
    assert body["response_format"]["json_schema"]["name"] == "scenario_opening_suggestions"
    system_msg, user_msg = body["messages"]
    assert system_msg["role"] == "system" and user_msg["role"] == "user"
    combined = system_msg["content"] + "\n" + user_msg["content"]
    for forbidden in (
        "Ana",
        "Bruno",
        "C1",
        "C2",
        "Player",
        "guarded and observant",
        "suspicious",
        "boisterous and impatient",
        "restless",
        "SECRET-KNOWLEDGE-C1",
        "SECRET-KNOWLEDGE-C2",
    ):
        assert forbidden not in combined
    assert user_msg["content"].startswith("SCENARIO CONTEXT:\n")
    assert '"world_directives": ""' in user_msg["content"]
    assert "\n\nFINAL OUTPUT CONTRACT" in user_msg["content"]

    doc = run.store.read_json(f"sessions/{SID}/presentation.json")
    assert isinstance(doc, dict) and isinstance(doc["operations"], dict)
    entry = doc["operations"]["opening-suggestions"]
    assert isinstance(entry, dict)
    assert entry["operation_id"] == "1" * 32
    assert entry["revision"] == 7
    assert entry["viewer_id"] == "C1"
    assert entry["payload"] == {"suggestions": EXPECTED_SUGGESTIONS}
    assert run.store.path(f"sessions/{SID}/state.json").read_bytes() == before_state

    # Evidence sink records agent="opening_suggest" and turn_number=0 across phases.
    assert isinstance(runtime.sink, Sink) and len(runtime.sink.records) == 3
    assert all(
        r.observation.agent == AGENT
        and r.observation.turn_number == 0
        and r.observation.session_id == SID
        for r in runtime.sink.records
    )


async def test_max_tokens_bounds_directives_and_language(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    _seed_empty(run, directives="  Keep cozy. No gore.  ")
    bodies: list[dict[str, JsonValue]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return _reply({"suggestions": list(MOCK_ITEMS)})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(_rt_store(tmp_path), client)
        await suggesting_openings.run(
            SuggestOpeningsInput(SessionId(SID), TokenCount(300)),
            store=run.store,
            locks=run.locks,
            call=_caller(runtime, language="Portuguese"),
            new_operation_id=lambda: "2" * 32,
        )
        _seed_empty(run, directives=" \n\t ")
        await suggesting_openings.run(
            SuggestOpeningsInput(SessionId(SID), TokenCount(4096)),
            store=run.store,
            locks=run.locks,
            call=_caller(runtime, language="Portuguese"),
            new_operation_id=lambda: "3" * 32,
        )

    assert bodies[0]["max_tokens"] == 300
    assert bodies[1]["max_tokens"] == 512
    msgs0 = bodies[0]["messages"]
    msgs1 = bodies[1]["messages"]
    assert isinstance(msgs0, list) and isinstance(msgs1, list)
    assert isinstance(msgs0[0], dict) and isinstance(msgs0[1], dict)
    assert isinstance(msgs1[1], dict)
    sys0 = msgs0[0]["content"]
    usr0 = msgs0[1]["content"]
    usr1 = msgs1[1]["content"]
    assert isinstance(sys0, str) and isinstance(usr0, str) and isinstance(usr1, str)
    assert "- Always respond and write in Portuguese." in sys0
    assert sys0.endswith(
        "- Always respond and write in Portuguese.\n"
        "- Do not use Unicode em dash (U+2014) or en dash (U+2013) anywhere in your writing; "
        "use commas, periods, or parentheses instead."
    )
    assert '"world_directives": "Keep cozy. No gore."' in usr0
    assert '"world_directives": ""' in usr1


async def test_already_started_and_missing_session_errors(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    run.seed()  # non-empty history (turns 1..10)
    calls = 0

    def handle(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _reply({"suggestions": list(MOCK_ITEMS)})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(_rt_store(tmp_path), client)
        with pytest.raises(
            ConversationAlreadyStartedError,
            match="Opening suggestions are available only before the first turn.",
        ):
            await suggesting_openings.run(
                SuggestOpeningsInput(SessionId(SID), TokenCount(2048)),
                store=run.store,
                locks=run.locks,
                call=_caller(runtime),
                new_operation_id=lambda: "4" * 32,
            )
        with pytest.raises(SessionNotFoundError):
            await suggesting_openings.run(
                SuggestOpeningsInput(SessionId("ghost"), TokenCount(2048)),
                store=run.store,
                locks=run.locks,
                call=_caller(runtime),
                new_operation_id=lambda: "5" * 32,
            )

    assert calls == 0
    assert not run.store.path(f"sessions/{SID}/presentation.json").exists()


async def test_presentation_seam_failure_and_retry_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path)
    _seed_empty(run)
    calls = 0

    def handle(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _reply({"suggestions": list(MOCK_ITEMS)})

    # A wrapper at the opening-suggestions presentation seam (the former engine.output).
    seen: list[OpeningSuggestionsPayload] = []
    failing = False

    async def upper(initial: OpeningSuggestionsPayload) -> OpeningSuggestionsPayload:
        seen.append(initial)
        if failing:
            raise RuntimeError("presentation boom")
        return OpeningSuggestionsPayload([item.upper() for item in initial.suggestions])

    monkeypatch.setattr(presenting_openings, "run", upper)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(_rt_store(tmp_path), client)
        transformed = await suggesting_openings.run(
            SuggestOpeningsInput(SessionId(SID), TokenCount(2048)),
            store=run.store,
            locks=run.locks,
            call=_caller(runtime),
            new_operation_id=lambda: "6" * 32,
        )
        assert transformed == OpeningSuggestionsPayload([s.upper() for s in EXPECTED_SUGGESTIONS])
        assert seen == [OpeningSuggestionsPayload(EXPECTED_SUGGESTIONS)]

        # Case 7: a failing presentation retains before failing; retry succeeds with 0 LLM calls.
        failing = True
        with pytest.raises(BoundaryError) as caught:
            await suggesting_openings.run(
                SuggestOpeningsInput(SessionId(SID), TokenCount(2048)),
                store=run.store,
                locks=run.locks,
                call=_caller(runtime),
                new_operation_id=lambda: "7" * 32,
            )
        err = caught.value
        assert (err.phase, err.operation, err.operation_id, err.committed) == (
            "output",
            "opening-suggestions",
            "7" * 32,
            False,
        )
        assert calls == 2
        monkeypatch.undo()
        recovered = await retrying_presentation.run(
            RetryInput(SessionId(SID), "opening-suggestions", "7" * 32),
            store=run.store,
            locks=run.locks,
            new_operation_id=lambda: "8" * 32,
        )
        assert recovered == OpeningSuggestionsPayload(EXPECTED_SUGGESTIONS)
        assert calls == 2


async def test_invalid_schema_retries_and_http_400_single_attempt(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    _seed_empty(run)
    calls = 0
    mode = "short_array"

    def handle(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if mode == "http_400":
            return httpx.Response(400, json={"error": {"message": "bad request"}})
        if mode == "short_array":
            return _reply({"suggestions": [MOCK_ITEMS[0], MOCK_ITEMS[1]]})
        if mode == "short_event":
            first = MOCK_ITEMS[0]
            assert isinstance(first, dict)
            return _reply(
                {
                    "suggestions": [
                        {
                            "event": "Too short.",
                            "conversation_hook": first["conversation_hook"],
                        },
                        MOCK_ITEMS[1],
                        MOCK_ITEMS[2],
                    ]
                }
            )
        return _reply({"suggestions": list(MOCK_ITEMS)})

    sleeps: list[float] = []
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(_rt_store(tmp_path), client)
        for bad_mode in ("short_array", "short_event"):
            mode = bad_mode
            before = calls
            with pytest.raises(CallError):
                await suggesting_openings.run(
                    SuggestOpeningsInput(SessionId(SID), TokenCount(2048)),
                    store=run.store,
                    locks=run.locks,
                    call=_caller(runtime, sleeps),
                    new_operation_id=lambda: "9" * 32,
                )
            assert calls - before == 3

        mode = "http_400"
        before = calls
        with pytest.raises(CallError):
            await suggesting_openings.run(
                SuggestOpeningsInput(SessionId(SID), TokenCount(2048)),
                store=run.store,
                locks=run.locks,
                call=_caller(runtime, sleeps),
                new_operation_id=lambda: "a" * 32,
            )
        assert calls - before == 1

    assert not run.store.path(f"sessions/{SID}/presentation.json").exists()
