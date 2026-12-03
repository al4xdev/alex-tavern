"""Source-ordered SDK admission and private access, through actual captured model calls."""

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from typing import Literal

import httpx
import pytest
from test_llm_exchange_connections import Bytes
from test_runtime_binding_connections import Sink, Store, forbidden, runtime_for

from backend_logic.llm.request.contracts import MessageError
from backend_logic.llm.request.json_snapshot import JsonSnapshotError
from backend_logic.llm.structured.schema.contracts import DefinitionError
from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.model.bind.run import run as bind
from backend_logic.plugins.model.call.pipeline import Pipe
from backend_logic.plugins.model.contracts import ModelInputError, Request
from backend_logic.plugins.model.ownership import Binding, ModelAccess
from backend_logic.runtime.application.capture.run import run as capture
from backend_logic.runtime.application.configure.contracts import Input as ChangeInput
from backend_logic.runtime.application.configure.run import run as configure
from backend_logic.runtime.application.contracts import RuntimeState, RuntimeUnavailableError
from backend_logic.runtime.config.encode.run import run as encode_config
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import JsonValue


class ObserverError(RuntimeError):
    pass


class Observer:
    """Private finite collector, not the missing sanitizing journal implementation."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0
        self.accesses: list[ModelAccess] = []
        self.secrets: list[tuple[str, ...]] = []

    def model_call(self, access: ModelAccess, *, sensitive_values: tuple[str, ...]) -> None:
        self.calls += 1
        if self.fail:
            raise ObserverError("observer failed")
        self.accesses.append(access)
        self.secrets.append(sensitive_values)


def scope(runtime: RuntimeState) -> Binding:
    return Binding(
        PluginId("dev.fixture.sdk"), SessionId("binding-session"), 7, "operation", capture(runtime)
    )


def candidate() -> Request:
    return Request([{"role": "user", "content": "visible"}], {"schema": {}}, 16, False)


BAD_MESSAGES: tuple[JsonValue, ...] = (None, False, 0, 1.5, "messages", {}, [])
BAD_SCHEMAS: tuple[JsonValue, ...] = (
    None,
    False,
    1,
    "schema",
    [],
    {},
    {"schema": None},
    {"schema": []},
    {"schema": False},
    {"schema": 1},
    {"schema": "object"},
)
RAW_NAMES: tuple[JsonValue, ...] = (None, False, 3, 1.5, "name", ["name"], {"nested": ["name"]})
ROOTS: tuple[JsonValue, ...] = (
    None,
    False,
    0,
    1.5,
    "raw — é",
    [],
    ["value"],
    {"value": [None, True]},
)


@pytest.mark.parametrize("turn", [True, False, 0, -1])
async def test_invalid_turn_scope_is_lazy_then_fails_before_access(
    tmp_path: Path, turn: int
) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        binding = replace(scope(runtime), turn_number=turn, session_id=SessionId(""))
        observer = Observer()
        service = bind(binding, observer=observer)
        assert observer.calls == 0
        # Multiple invalid candidates establish the original turn -> session -> budget order.
        with pytest.raises(ModelInputError) as caught:
            await service.call_json(Request(None, None, 0))
        assert caught.value.code == "turn" and observer.calls == 0


async def test_invalid_session_scope_precedes_budget_and_payload_shape(tmp_path: Path) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        observer = Observer()
        service = bind(replace(scope(runtime), session_id=SessionId("")), observer=observer)
        with pytest.raises(ModelInputError) as caught:
            await service.call_json(Request(None, None, 0))
        assert caught.value.code == "session" and observer.calls == 0


@pytest.mark.parametrize("budget", [True, False, 0, -1])
async def test_invalid_budget_shape_precedes_payload_admission(tmp_path: Path, budget: int) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        observer = Observer()
        service = bind(scope(runtime), observer=observer)
        with pytest.raises(ModelInputError) as caught:
            await service.call_json(Request(None, None, budget))
        assert caught.value.code == "budget" and observer.calls == 0


@pytest.mark.parametrize("messages", BAD_MESSAGES)
async def test_invalid_message_array_shape_precedes_schema(
    tmp_path: Path, messages: JsonValue
) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        observer = Observer()
        service = bind(scope(runtime), observer=observer)
        with pytest.raises(ModelInputError) as caught:
            await service.call_json(Request(messages, None))
        assert caught.value.code == "messages" and observer.calls == 0


@pytest.mark.parametrize("schema", BAD_SCHEMAS)
async def test_invalid_schema_shape_has_no_access_or_gateway_effect(
    tmp_path: Path, schema: JsonValue
) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        observer = Observer()
        service = bind(scope(runtime), observer=observer)
        with pytest.raises(ModelInputError) as caught:
            await service.call_json(replace(candidate(), json_schema=schema))
        assert caught.value.code == "schema" and observer.calls == 0
        assert isinstance(runtime.sink, Sink) and runtime.sink.records == []


async def test_scope_shape_admission_does_not_trim_or_claim_resource_availability(
    tmp_path: Path,
) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        binding = replace(scope(runtime), session_id=SessionId(" "), operation_id=None)
        runtime.lifetime.available = False
        await client.aclose()
        observer = Observer()
        pipe = Pipe.get(candidate(), binding=binding).admit_scope_and_shape()
        pipe.record_access(observer=observer)
        assert pipe.container.admitted and pipe.container.observed
        assert observer.accesses[0].session_id == " "
        assert observer.accesses[0].operation_id is None
        assert observer.accesses[0].schema_name == ""
        assert pipe.container.messages is None and pipe.container.call is None


@pytest.mark.parametrize("name", RAW_NAMES)
async def test_access_preserves_nontext_schema_name_without_coercion(
    tmp_path: Path, name: JsonValue
) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        observer = Observer()
        initial = replace(candidate(), json_schema={"name": name, "schema": {}})
        pipe = Pipe.get(initial, binding=scope(runtime)).admit_scope_and_shape()
        pipe.record_access(observer=observer)
        access = observer.accesses[0]
        assert access.plugin_id == "dev.fixture.sdk" and access.session_id == "binding-session"
        assert access.turn_number == 7 and access.operation_id == "operation"
        assert access.max_tokens == 16 and access.schema_name == name
        assert type(access.schema_name) is type(name)
        assert observer.secrets == [()]
        if isinstance(name, (list, dict)):
            assert access.schema_name is not name


async def test_access_name_detaches_caller_nested_mutable_values(tmp_path: Path) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        values: list[JsonValue] = ["original"]
        name: dict[str, JsonValue] = {"values": values}
        observer = Observer()
        Pipe.get(
            replace(candidate(), json_schema={"name": name, "schema": {}}), binding=scope(runtime)
        ).admit_scope_and_shape().record_access(observer=observer)
        values.append("caller mutation")
        assert observer.accesses[0].schema_name == {"values": ["original"]}
        observed = observer.accesses[0].schema_name
        assert isinstance(observed, dict)
        observed["extra"] = True
        assert name == {"values": ["original", "caller mutation"]}


@pytest.mark.parametrize("kind", ["cycle", "infinite"])
async def test_access_name_snapshot_rejects_invalid_json_before_observer(
    tmp_path: Path, kind: Literal["cycle", "infinite"]
) -> None:
    # Port correction: finite acyclic audit JSON, unlike source journal's NaN/Infinity encoding.
    # Snapshot errors precede observation; they are not evidence that a model call occurred.
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        cycle: list[JsonValue] = []
        cycle.append(cycle)
        name: JsonValue = cycle if kind == "cycle" else float("inf")
        observer = Observer()
        pipe = Pipe.get(
            replace(candidate(), json_schema={"name": name, "schema": {}}), binding=scope(runtime)
        ).admit_scope_and_shape()
        with pytest.raises(JsonSnapshotError):
            pipe.record_access(observer=observer)
        assert pipe.container.admitted and not pipe.container.observed
        assert observer.calls == 0


async def test_access_observer_failure_precedes_invalid_messages_and_definition(
    tmp_path: Path,
) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        binding = scope(runtime)
        runtime.lifetime.available = False
        observer = Observer(fail=True)
        pipe = Pipe.get(Request([None], {"schema": {"unsupported": True}}), binding=binding)
        pipe.admit_scope_and_shape()
        with pytest.raises(ObserverError):
            pipe.record_access(observer=observer)
        assert observer.calls == 1 and not pipe.container.observed
        assert pipe.container.messages is None and pipe.container.response is None
        assert isinstance(runtime.sink, Sink) and runtime.sink.records == []


@pytest.mark.parametrize("failure", ["messages", "definition", "observer", "closed", "unavailable"])
async def test_actual_call_failure_order_preserves_access_before_later_boundaries(
    tmp_path: Path, failure: Literal["messages", "definition", "observer", "closed", "unavailable"]
) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        binding = scope(runtime)
        observer = Observer(fail=failure == "observer")
        service = bind(binding, observer=observer)
        initial = candidate()
        if failure in ("messages", "observer"):
            initial = replace(initial, messages=[None])
        if failure in ("definition", "observer"):
            initial = replace(initial, json_schema={"schema": {"unsupported": True}})
        if failure == "closed":
            await client.aclose()
        elif failure == "unavailable":
            runtime.lifetime.available = False
        expected = (
            MessageError
            if failure == "messages"
            else DefinitionError
            if failure == "definition"
            else ObserverError
            if failure == "observer"
            else RuntimeUnavailableError
        )
        with pytest.raises(expected):
            await service.call_json(initial)
        assert observer.calls == 1
        assert len(observer.accesses) == (0 if failure == "observer" else 1)
        assert isinstance(runtime.sink, Sink) and runtime.sink.records == []


@pytest.mark.parametrize("value", ROOTS)
async def test_public_service_returns_raw_generic_json_roots_not_private_call_output(
    tmp_path: Path, value: JsonValue
) -> None:
    observer = Observer()
    sent: list[httpx.Request] = []

    def handle(item: httpx.Request) -> httpx.Response:
        assert observer.calls == 1
        envelope: JsonValue = {
            "choices": [{"message": {"content": json.dumps(value, ensure_ascii=False)}}]
        }
        sent.append(item)
        return httpx.Response(200, stream=Bytes(json.dumps(envelope).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        service = bind(scope(runtime), observer=observer)
        for private in ("config", "client", "binding", "defaults", "observer"):
            assert not hasattr(service, private)
        result = await service.call_json(candidate())
        assert result == value and type(result) is type(value)
        assert len(sent) == 1 and observer.accesses[0].schema_name == ""
        assert isinstance(runtime.sink, Sink)
        assert [record.phase for record in runtime.sink.records] == [
            "pre_credentials",
            "pre_dispatch",
            "post_dispatch",
        ]
        assert all(
            record.observation.agent == "plugin:dev.fixture.sdk" for record in runtime.sink.records
        )
        assert all(
            record.observation.operation_id == "operation" for record in runtime.sink.records
        )


async def test_one_access_covers_three_actual_generation_attempts_and_language_override(
    tmp_path: Path,
) -> None:
    observer = Observer()
    received: list[httpx.Request] = []
    sleeps: list[float] = []
    schema: dict[str, JsonValue] = {
        "name": None,
        "schema": {},
        "strict": False,
        "vendor": {"flag": True},
    }
    expected: JsonValue = {
        "model": "",
        "messages": [
            {
                "role": "system",
                "content": (
                    "- Do not use Unicode em dash (U+2014) or en dash (U+2013) anywhere in your "
                    "writing; use commas, periods, or parentheses instead."
                ),
            },
            {"role": "user", "content": "visible"},
        ],
        "max_tokens": 16,
        "stream": False,
        "cache_prompt": True,
        "response_format": {"type": "json_schema", "json_schema": schema},
    }

    async def sleep(delay: float) -> None:
        sleeps.append(delay)

    def handle(item: httpx.Request) -> httpx.Response:
        assert observer.calls == 1
        assert (
            item.content == json.dumps(expected, ensure_ascii=False, separators=(",", ":")).encode()
        )
        received.append(item)
        if len(received) == 1:
            return httpx.Response(503, stream=Bytes(b"temporary"))
        content = "invalid JSON" if len(received) == 2 else "[]"
        body: JsonValue = {"choices": [{"message": {"content": content}}]}
        return httpx.Response(200, stream=Bytes(json.dumps(body).encode()))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        service = bind(scope(runtime), observer=observer, sleep=sleep)
        result = await service.call_json(replace(candidate(), json_schema=schema))
        assert result == [] and len(received) == 3 and sleeps == [0.5, 1.0]
        assert observer.calls == 1 and observer.accesses[0].schema_name is None
        assert isinstance(runtime.sink, Sink) and len(runtime.sink.records) == 9
        assert schema == {"name": None, "schema": {}, "strict": False, "vendor": {"flag": True}}


async def test_service_keeps_old_config_and_secrets_while_waiting_same_session_lock(
    tmp_path: Path,
) -> None:
    observers = (Observer(), Observer())
    received: list[httpx.Request] = []

    def handle(item: httpx.Request) -> httpx.Response:
        index = len(received)
        assert index < 2 and observers[index].calls == 1
        language = "Portuguese" if index == 0 else "English"
        model = "old-model" if index == 0 else "new-model"
        secret = "old-key" if index == 0 else "new-key"
        body: JsonValue = {
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        f"- Always respond and write in {language}.\n"
                        "- Do not use Unicode em dash (U+2014) or en dash (U+2013) anywhere "
                        "in your writing; use commas, periods, or parentheses instead.\n\n"
                        "Return only one JSON object that conforms exactly to this JSON Schema. "
                        "Do not add markdown or keys outside the schema:\n{}"
                    ),
                },
                {"role": "user", "content": "visible"},
            ],
            "max_tokens": 8192,
            "stream": False,
            "response_format": {"type": "json_object"},
            "thinking": {"type": "enabled"},
            "reasoning_effort": "low",
        }
        assert str(item.url) == "https://api.deepseek.com/chat/completions"
        assert item.headers["authorization"] == "Bearer " + secret
        assert item.content == json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        assert observers[index].secrets == [(secret,)]
        received.append(item)
        return httpx.Response(200, stream=Bytes(b'{"choices":[{"message":{"content":"{}"}}]}'))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        document = encode_config(runtime.current.stored)
        document["active_provider"] = "deepseek"
        providers = document["providers"]
        assert isinstance(providers, dict)
        remote = providers["deepseek"]
        assert isinstance(remote, dict)
        remote["model"], remote["api_key"] = "old-model", "old-key"
        configure(ChangeInput(document), runtime=runtime)
        old = bind(scope(runtime), observer=observers[0])
        lock = runtime.locks.session("binding-session")
        started = asyncio.Event()
        await lock.acquire()
        initial = replace(candidate(), use_configured_language=True)

        async def operation() -> JsonValue:
            started.set()
            async with lock:
                return await old.call_json(initial)

        waiting = asyncio.create_task(operation())
        await started.wait()
        try:
            document["language"] = "English"
            remote["model"], remote["api_key"] = "new-model", "new-key"
            configure(ChangeInput(document), runtime=runtime)
            current = bind(scope(runtime), observer=observers[1])
            assert observers[0].calls == observers[1].calls == 0 and not waiting.done()
        finally:
            lock.release()
            result = await waiting
        assert result == {}
        async with lock:
            assert await current.call_json(initial) == {}
        assert len(received) == 2
        assert (
            observers[0].accesses[0].operation_id
            == observers[1].accesses[0].operation_id
            == "operation"
        )


def test_missing_pipeline_scope_and_unadmitted_access_are_not_ready() -> None:
    pipe = Pipe()
    observer = Observer()
    with pytest.raises(RuntimeError, match="input and operation binding"):
        pipe.admit_scope_and_shape()
    pipe.container.input = candidate()
    with pytest.raises(RuntimeError, match="input and operation binding"):
        pipe.admit_scope_and_shape()
    with pytest.raises(RuntimeError, match="admitted input and binding"):
        pipe.record_access(observer=observer)
    assert not pipe.container.admitted and not pipe.container.observed and observer.calls == 0


async def test_access_requires_admission_even_with_complete_binding(tmp_path: Path) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        runtime = runtime_for(Store(tmp_path), client)
        observer = Observer()
        pipe = Pipe()
        pipe.container.binding = scope(runtime)
        with pytest.raises(RuntimeError, match="input and operation binding"):
            pipe.admit_scope_and_shape()
        pipe.container.input = candidate()
        with pytest.raises(RuntimeError, match="admitted input and binding"):
            pipe.record_access(observer=observer)
        assert observer.calls == 0 and not pipe.container.observed
        pipe.admit_scope_and_shape().record_access(observer=observer)
        assert observer.calls == 1 and pipe.container.observed
