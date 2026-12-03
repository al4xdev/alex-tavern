"""Finite architectural connections, repeated with real leaves after delegation."""

import json
from copy import deepcopy
from pathlib import Path
from typing import Literal

import httpx
import pytest
from test_llm_exchange_connections import Bytes
from test_runtime_ownership_connections import (
    Client,
    Evidence,
    Factory,
    Installer,
    Reporter,
    Sink,
    SyntheticError,
    clock,
)

from backend_logic.llm.evidence.contracts import SchemaEnvelopeEvidence
from backend_logic.llm.request.contracts import (
    JsonSchema,
    JsonSchemaEnvelope,
    MessageError,
    SchemaDefinitionSlot,
    SchemaEnvelopeDocument,
    SchemaEnvelopeField,
    SchemaExtensionField,
    SchemaName,
    SchemaNameField,
    SchemaStrictField,
)
from backend_logic.llm.request.schema_envelope.decode.pipeline import Pipe as DecodePipe
from backend_logic.llm.request.schema_envelope.decode.run import run as decode
from backend_logic.llm.request.schema_envelope.encode.pipeline import Pipe as EncodePipe
from backend_logic.llm.request.schema_envelope.encode.run import run as encode
from backend_logic.llm.structured.schema.contracts import DefinitionError
from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.model.bind.run import run as bind
from backend_logic.plugins.model.call.pipeline import Pipe as SdkPipe
from backend_logic.plugins.model.contracts import ModelInputError, Request
from backend_logic.plugins.model.ownership import AccessObserver, Binding, ModelAccess
from backend_logic.runtime.application.capture.run import run as capture
from backend_logic.runtime.application.configure.contracts import Input as ChangeInput
from backend_logic.runtime.application.configure.run import run as configure
from backend_logic.runtime.application.contracts import Input
from backend_logic.runtime.application.run import run as application
from backend_logic.runtime.config.encode.run import run as encode_config
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.runtime.paths import RuntimePaths
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import JsonValue


class Observer:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.accesses: list[ModelAccess] = []
        self.secrets: list[tuple[str, ...]] = []

    def model_call(self, access: ModelAccess, *, sensitive_values: tuple[str, ...]) -> None:
        if self.fail:
            raise SyntheticError("access observer")
        self.accesses.append(access)
        self.secrets.append(sensitive_values)


def finite_leaves(monkeypatch: pytest.MonkeyPatch) -> None:
    def admit_envelope(pipe: DecodePipe) -> DecodePipe:
        initial = pipe.container.input
        assert isinstance(initial, dict) and isinstance(initial.get("schema"), dict)
        assert initial.keys() <= {"name", "schema", "strict", "vendor"}
        pipe.container.document = SchemaEnvelopeDocument(deepcopy(initial))
        return pipe

    def classify(pipe: DecodePipe) -> DecodePipe:
        document, definition = pipe.container.document, pipe.container.definition
        assert document is not None and definition is not None
        name = document.get("name")
        if tuple(document) == ("name", "schema") and isinstance(name, str):
            pipe.container.response = JsonSchema(SchemaName(name), definition)
        else:
            fields: list[SchemaEnvelopeField] = []
            for key, value in document.items():
                if key == "schema":
                    fields.append(SchemaDefinitionSlot())
                elif key == "name":
                    fields.append(SchemaNameField(value))
                elif key == "strict":
                    fields.append(SchemaStrictField(value))
                else:
                    assert key == "vendor"
                    fields.append(SchemaExtensionField(key, value))
            pipe.container.response = JsonSchemaEnvelope(definition, tuple(fields))
        return pipe

    def assemble(pipe: EncodePipe) -> EncodePipe:
        initial, definition = pipe.container.input, pipe.container.definition
        assert initial is not None and definition is not None
        document: dict[str, JsonValue] = {}
        if isinstance(initial, JsonSchema):
            document = {"name": initial.name, "schema": definition}
        else:
            for item in initial.fields:
                if isinstance(item, SchemaDefinitionSlot):
                    document["schema"] = definition
                elif isinstance(item, SchemaNameField):
                    document["name"] = item.value
                elif isinstance(item, SchemaStrictField):
                    document["strict"] = item.value
                else:
                    assert item.name == "vendor"
                    document[item.name] = item.value
        pipe.container.document = SchemaEnvelopeDocument(deepcopy(document))
        return pipe

    def admit_sdk(pipe: SdkPipe) -> SdkPipe:
        initial, binding = pipe.container.input, pipe.container.binding
        assert initial is not None and binding is not None
        assert binding.turn_number == 1 and binding.session_id == "session"
        if initial.max_tokens == 0:
            raise ModelInputError("budget")
        assert initial.max_tokens == 16
        assert isinstance(initial.messages, list) and initial.messages
        assert isinstance(initial.json_schema, dict)
        assert isinstance(initial.json_schema.get("schema"), dict)
        pipe.container.admitted = True
        return pipe

    def access_sdk(pipe: SdkPipe, *, observer: AccessObserver) -> SdkPipe:
        initial, binding = pipe.container.input, pipe.container.binding
        assert initial is not None and binding is not None and pipe.container.admitted
        assert isinstance(initial.json_schema, dict)
        observer.model_call(
            ModelAccess(
                binding.plugin_id,
                binding.session_id,
                binding.turn_number,
                binding.operation_id,
                TokenCount(initial.max_tokens),
                deepcopy(initial.json_schema.get("name", "")),
            ),
            sensitive_values=tuple(
                secret.value
                for secret in binding.model.defaults.provider.secrets.values()
                if secret.value
            ),
        )
        pipe.container.observed = True
        return pipe

    monkeypatch.setattr(DecodePipe, "admit_envelope", admit_envelope)
    monkeypatch.setattr(DecodePipe, "classify", classify)
    monkeypatch.setattr(EncodePipe, "assemble", assemble)
    monkeypatch.setattr(SdkPipe, "admit_scope_and_shape", admit_sdk)
    monkeypatch.setattr(SdkPipe, "record_access", access_sdk)


@pytest.mark.parametrize("finite", [True, False])
@pytest.mark.parametrize("shape", [0, 1, 2])
def test_outer_presence_and_order_cross_actual_inner_codec(
    monkeypatch: pytest.MonkeyPatch, finite: bool, shape: int
) -> None:
    if finite:
        finite_leaves(monkeypatch)
    document: dict[str, JsonValue]
    if shape == 0:
        document = {"name": "core", "schema": {}}
    elif shape == 1:
        document = {"schema": {}}
    else:
        document = {"strict": None, "schema": {}, "name": None, "vendor": [False, "é"]}
    response = decode(document)
    result = encode(response)
    assert result == document and tuple(result) == tuple(document)
    assert isinstance(response, JsonSchema) == (shape == 0)
    document["name"] = "caller mutation"
    assert result.get("name") != "caller mutation"


@pytest.mark.parametrize("finite", [True, False])
@pytest.mark.parametrize("provider", ["llama_cpp", "deepseek"])
async def test_bound_sdk_uses_old_config_full_schema_and_one_access_across_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    finite: bool,
    provider: Literal["llama_cpp", "deepseek"],
) -> None:
    if finite:
        finite_leaves(monkeypatch)
    events: list[str] = []
    received: list[bytes] = []
    sleeps: list[float] = []
    sink, observer = Sink(), Observer()
    definition: dict[str, JsonValue] = {"type": "array", "items": {"type": "string"}}
    envelope: dict[str, JsonValue] = {
        "strict": None,
        "schema": definition,
        "name": None,
        "vendor": {"hint": "café", "api_key": "old-secret"},
    }
    punctuation = (
        "- Do not use Unicode em dash (U+2014) or en dash (U+2013) anywhere in your writing; "
        "use commas, periods, or parentheses instead."
    )
    system = "- Always respond and write in Portuguese.\n" + punctuation
    if provider == "deepseek":
        system += (
            "\n\nReturn only one JSON object that conforms exactly to this JSON Schema. "
            "Do not add markdown or keys outside the schema:\n"
            + json.dumps(definition, ensure_ascii=False, separators=(",", ":"))
        )
    expected: dict[str, JsonValue] = {
        "model": "old-model",
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": "café"}],
        "max_tokens": 8192 if provider == "deepseek" else 16,
        "stream": False,
    }
    if provider == "llama_cpp":
        expected["cache_prompt"] = True
        expected["response_format"] = {"type": "json_schema", "json_schema": envelope}
    else:
        expected["response_format"] = {"type": "json_object"}
        expected["thinking"] = {"type": "enabled"}
        expected["reasoning_effort"] = "low"

    def handle(item: httpx.Request) -> httpx.Response:
        assert (
            item.content == json.dumps(expected, ensure_ascii=False, separators=(",", ":")).encode()
        )
        if provider == "deepseek":
            assert item.headers["authorization"] == "Bearer old-secret"
        else:
            assert "authorization" not in item.headers
        received.append(item.content)
        content = "not-json" if len(received) == 1 else '["é"]'
        body: dict[str, JsonValue] = {"choices": [{"message": {"content": content}}]}
        return httpx.Response(200, stream=Bytes(json.dumps(body, ensure_ascii=False).encode()))

    async def sleep(delay: float) -> None:
        sleeps.append(delay)

    async with application(
        Input(RuntimePaths(tmp_path, tmp_path)),
        plugins=Factory(events),
        installer=Installer(events),
        reporter=Reporter(),
        now=clock,
        evidence=Evidence(sink),
        client_factory=lambda: Client(events, handle),
    ) as runtime:
        document = encode_config(runtime.current.stored)
        document["active_provider"], document["language"] = provider, "Portuguese"
        providers = document["providers"]
        assert isinstance(providers, dict)
        selected = providers[provider]
        assert isinstance(selected, dict)
        selected["model"] = "old-model"
        if provider == "deepseek":
            selected["api_key"] = "old-secret"
        configure(ChangeInput(document), runtime=runtime)
        old = capture(runtime)
        service = bind(
            Binding(PluginId("demo"), SessionId("session"), 1, "operation", old),
            observer=observer,
            sleep=sleep,
        )
        selected["model"], document["language"] = "new-model", "Japanese"
        if provider == "deepseek":
            selected["api_key"] = "new-secret"
        configure(ChangeInput(document), runtime=runtime)
        async with runtime.locks.session("session"):
            value = await service.call_json(
                Request([{"role": "user", "content": "café"}], envelope, 16)
            )
        assert value == ["é"]
        assert len(received) == 2 and len(sleeps) == 1
        assert len(observer.accesses) == 1
        assert observer.accesses[0].schema_name is None
        assert observer.accesses[0].operation_id == "operation"
        assert (
            observer.secrets == [("old-secret",)]
            if provider == "deepseek"
            else observer.secrets == [()]
        )
        assert old.defaults.provider.settings.model == "old-model"
        assert runtime.current.active.provider.settings.model == "new-model"
        for record in sink.records:
            assert record.observation.agent == "plugin:demo"
            semantic = record.request.response
            assert isinstance(semantic, SchemaEnvelopeEvidence)
            assert tuple(semantic.document) == tuple(envelope)
            vendor = semantic.document["vendor"]
            assert isinstance(vendor, dict) and vendor["api_key"] == "[REDACTED]"
            assert semantic.document["name"] is None
    assert envelope["vendor"] == {"hint": "café", "api_key": "old-secret"}


@pytest.mark.parametrize("finite", [True, False])
@pytest.mark.parametrize("failure", ["observer", "messages", "schema", "budget"])
async def test_basic_shape_then_access_then_wire_admission_fail_before_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, finite: bool, failure: str
) -> None:
    if finite:
        finite_leaves(monkeypatch)
    events: list[str] = []
    sink, observer = Sink(), Observer(fail=failure == "observer")

    def handle(item: httpx.Request) -> httpx.Response:
        raise AssertionError("No model dispatch permitted")

    async with application(
        Input(RuntimePaths(tmp_path, tmp_path)),
        plugins=Factory(events),
        installer=Installer(events),
        reporter=Reporter(),
        now=clock,
        evidence=Evidence(sink),
        client_factory=lambda: Client(events, handle),
    ) as runtime:
        service = bind(
            Binding(PluginId("demo"), SessionId("session"), 1, None, capture(runtime)),
            observer=observer,
        )
        messages: list[JsonValue] = (
            [42]
            if failure in ("observer", "messages")
            else [{"role": "user", "content": "visible"}]
        )
        request = Request(
            messages, {"schema": {"unsupported": True}}, 0 if failure == "budget" else 16
        )
        with pytest.raises(Exception) as error:
            async with runtime.locks.session("session"):
                await service.call_json(request)
        if failure == "observer":
            assert isinstance(error.value, SyntheticError)
        elif failure == "budget":
            assert isinstance(error.value, ModelInputError) and error.value.code == "budget"
        elif failure == "messages":
            assert isinstance(error.value, MessageError)
        else:
            assert isinstance(error.value, DefinitionError)
        assert len(observer.accesses) == (1 if failure in ("messages", "schema") else 0)
        assert not sink.records
