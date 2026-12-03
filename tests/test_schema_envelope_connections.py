"""Actual envelope codecs and mocked logical calls, not remote schema capabilities.

Generic any-JSON roots below are admission fixtures, not evidence of a natural owned
SDK caller or a provider accepting that root. No SDK leaves are patched or owned here.
"""

import json
from copy import deepcopy
from dataclasses import replace
from typing import Literal

import httpx
import pytest
from test_builtin_provider_connections import Kind, Sink, fixture
from test_builtin_provider_connections import initial as call_input
from test_llm_exchange_connections import Adapter as ExchangeAdapter
from test_request_preparation_connections import FakeAdapter
from test_wave01_llm_request_prepare import Adapter as WaveAdapter

from backend_logic.llm.call.contracts import Fresh
from backend_logic.llm.call.run import run as call
from backend_logic.llm.evidence.contracts import SchemaEnvelopeEvidence
from backend_logic.llm.request.contracts import (
    Adapter,
    JsonSchema,
    JsonSchemaEnvelope,
    Message,
    SchemaDefinitionSlot,
    SchemaEnvelopeField,
    SchemaExtensionField,
    SchemaName,
    SchemaNameField,
    SchemaStrictField,
)
from backend_logic.llm.request.contracts import Fresh as FreshRequest
from backend_logic.llm.request.prepare.run import run as prepare_request
from backend_logic.llm.request.schema_envelope.contracts import SchemaEnvelopeError
from backend_logic.llm.request.schema_envelope.decode import pipeline as decoding
from backend_logic.llm.request.schema_envelope.decode.pipeline import Pipe as DecodePipe
from backend_logic.llm.request.schema_envelope.decode.run import run as decode
from backend_logic.llm.request.schema_envelope.encode.pipeline import Pipe as EncodePipe
from backend_logic.llm.request.schema_envelope.encode.run import run as encode
from backend_logic.llm.response.extract.contracts import ProviderContent
from backend_logic.llm.response.parse.contracts import Input as ParseInput
from backend_logic.llm.response.parse.run import run as parse
from backend_logic.llm.structured.admit.contracts import ValueOutput
from backend_logic.llm.structured.schema.contracts import AdmittedSchema, DefinitionError
from backend_logic.llm.structured.schema.decode.run import run as decode_definition
from backend_logic.llm.target.contracts import ApiBase, EffectiveTarget, ModelName
from backend_logic.runtime.config.providers.contracts import ProviderId, TokenCount
from backend_logic.runtime.providers.contracts import Registry
from backend_logic.storage.files import JsonValue


@pytest.mark.parametrize("kind", ["request", "wave", "exchange"])
def test_shared_adapter_fakes_accept_the_precise_envelope_handoff(
    kind: Literal["request", "wave", "exchange"],
) -> None:
    document: dict[str, JsonValue] = {
        "strict": None,
        "schema": {"type": "object", "additionalProperties": False},
        "name": None,
        "vendor": [False],
    }
    response = decode(document)
    adapter: Adapter
    if kind == "request":
        adapter = FakeAdapter(ProviderId("fixture"), "native_schema")
    elif kind == "wave":
        adapter = WaveAdapter()
    else:
        adapter = ExchangeAdapter()
    initial = FreshRequest(
        EffectiveTarget(ProviderId("fixture"), ModelName("model"), ApiBase(""), False),
        (Message("user", "visible material"),),
        response,
        TokenCount(16),
        "",
    )
    output = prepare_request(initial, adapter=adapter)
    assert output.response is response and encode(response) == document
    if kind == "exchange":
        # This finite provider deliberately adapts only the inner definition into its wire.
        assert output.request.body["schema"] == document["schema"]
        assert output.request.body["format"] == "json_schema"
    else:
        assert output.request.body["response_format"] == {
            "type": "json_schema",
            "json_schema": document,
        }


@pytest.mark.parametrize(
    ("document", "canonical"),
    [
        ({"name": "core", "schema": {}}, True),
        ({"name": "", "schema": {}}, True),
        ({"schema": {}, "name": "reordered"}, False),
        ({"schema": {}}, False),
        ({"name": None, "schema": {}}, False),
        ({"name": False, "schema": {}}, False),
        ({"name": 1, "schema": {}}, False),
        ({"name": 1.0, "schema": {}}, False),
        ({"name": [True, None], "schema": {}}, False),
        ({"name": {"provider": "opaque"}, "schema": {}}, False),
        ({"name": "named", "schema": {}, "strict": False}, False),
        ({"Schema": "extension", "schema": {}, "Name": None, "Strict": True, "": 0}, False),
        (
            {
                "vendor": {"z": [1, True, None], "a": "ação"},
                "schema": {"description": None, "properties": {}, "type": "object"},
                "strict": None,
                "name": None,
            },
            False,
        ),
    ],
)
def test_exact_envelope_roundtrip_keeps_presence_types_and_both_orders(
    document: dict[str, JsonValue], canonical: bool
) -> None:
    before = deepcopy(document)
    response = decode(document)
    result = encode(response)
    assert isinstance(response, JsonSchema) is canonical
    assert isinstance(response, JsonSchemaEnvelope) is not canonical
    # JSON spelling distinguishes bool/int/float while also observing nested insertion order.
    assert json.dumps(result, ensure_ascii=False) == json.dumps(document, ensure_ascii=False)
    assert tuple(result) == tuple(document) and result is not document
    assert result["schema"] is not document["schema"]
    if isinstance(response, JsonSchemaEnvelope):
        slots = [field for field in response.fields if isinstance(field, SchemaDefinitionSlot)]
        assert len(slots) == 1 and not hasattr(slots[0], "value")
    assert document == before


@pytest.mark.parametrize("strict", [None, False, True, 0, 1.0, "provider-owned", {"flag": None}])
def test_native_strict_is_opaque_metadata_not_a_local_definition_constraint(
    strict: JsonValue,
) -> None:
    source: dict[str, JsonValue] = {"strict": strict, "schema": {}}
    response = decode(source)
    assert isinstance(response, JsonSchemaEnvelope)
    assert isinstance(response.fields[0], SchemaStrictField)
    output = encode(response)
    assert json.dumps(output) == json.dumps(source)
    parsed = parse(ParseInput(ProviderContent("null"), response))
    assert isinstance(parsed, ValueOutput) and parsed.value is None
    assert parsed.checked_schema is response.definition


def test_metadata_aliases_are_owned_once_and_encoding_cannot_mutate_the_response() -> None:
    shared: list[JsonValue] = [{"flag": True}]
    source: dict[str, JsonValue] = {
        "name": shared,
        "schema": {},
        "strict": shared,
        "vendor": {"same": shared},
    }
    response = decode(source)
    assert isinstance(response, JsonSchemaEnvelope)
    name, slot, strict, extension = response.fields
    assert isinstance(name, SchemaNameField) and isinstance(slot, SchemaDefinitionSlot)
    assert isinstance(strict, SchemaStrictField) and isinstance(extension, SchemaExtensionField)
    assert isinstance(extension.value, dict)
    assert name.value is strict.value is extension.value["same"]
    assert name.value is not shared
    shared.append("caller mutation")
    output = encode(response)
    vendor = output["vendor"]
    assert isinstance(vendor, dict)
    assert output["name"] is output["strict"] is vendor["same"]
    name_value = output["name"]
    assert isinstance(name_value, list) and name_value == [{"flag": True}]
    assert name_value is not name.value
    name_value.append("encoded output mutation")
    assert name.value == [{"flag": True}]
    assert encode(response)["name"] == [{"flag": True}]
    assert shared == [{"flag": True}, "caller mutation"]


def test_deep_metadata_uses_iterative_snapshot_without_claiming_downstream_serializer_depth() -> (
    None
):
    value: JsonValue = 0
    for _ in range(2200):
        value = [value]
    response = decode({"schema": {}, "vendor": value})
    result = encode(response)
    cursor = result["vendor"]
    assert cursor is not value
    for _ in range(2200):
        assert isinstance(cursor, list) and len(cursor) == 1
        cursor = cursor[0]
    assert cursor == 0


@pytest.mark.parametrize(
    "document",
    [
        None,
        [],
        {},
        {"name": "missing"},
        {"schema": None},
        {"schema": []},
        {"schema": True},
        {"schema": 1},
    ],
)
def test_outer_shape_failures_have_fixed_error_and_never_publish(document: JsonValue) -> None:
    pipe = DecodePipe.get(document)
    with pytest.raises(SchemaEnvelopeError, match="^Invalid provider JSON-schema envelope$"):
        pipe.admit_envelope()
    assert pipe.container.document is None and pipe.container.definition is None
    assert pipe.container.response is None


@pytest.mark.parametrize("fault", ["nan", "infinity", "cycle", "subclass"])
def test_invalid_wire_json_fails_before_definition_child(
    fault: Literal["nan", "infinity", "cycle", "subclass"], monkeypatch: pytest.MonkeyPatch
) -> None:
    class NonJsonInteger(int):
        pass

    value: JsonValue
    if fault == "cycle":
        cycle: list[JsonValue] = []
        cycle.append(cycle)
        value = cycle
    elif fault == "subclass":
        value = NonJsonInteger(1)
    else:
        value = float("nan" if fault == "nan" else "inf")

    def forbidden(initial: JsonValue) -> AdmittedSchema:
        raise AssertionError("Outer finite JSON must be admitted before the definition child")

    monkeypatch.setattr(decoding, "decode_definition", forbidden)
    with pytest.raises(SchemaEnvelopeError, match="^Invalid provider JSON-schema envelope$"):
        decode({"schema": {}, "private-metadata": value})


def test_inner_definition_error_is_not_reclassified_as_an_outer_error() -> None:
    pipe = DecodePipe.get({"name": None, "schema": {"strict": True}}).admit_envelope()
    with pytest.raises(DefinitionError):
        pipe.decode_definition()
    assert pipe.container.document == {"name": None, "schema": {"strict": True}}
    assert pipe.container.definition is None and pipe.container.response is None


@pytest.mark.parametrize(
    "fields",
    [
        (),
        (SchemaNameField(None),),
        (SchemaDefinitionSlot(), SchemaDefinitionSlot()),
        (SchemaDefinitionSlot(), SchemaNameField(None), SchemaNameField("second")),
        (SchemaDefinitionSlot(), SchemaStrictField(False), SchemaStrictField(True)),
        (
            SchemaDefinitionSlot(),
            SchemaExtensionField("vendor", 1),
            SchemaExtensionField("vendor", 2),
        ),
        (SchemaDefinitionSlot(), SchemaExtensionField("schema", {})),
        (SchemaDefinitionSlot(), SchemaExtensionField("name", None)),
        (SchemaDefinitionSlot(), SchemaExtensionField("strict", False)),
    ],
)
def test_encoding_rejects_duplicate_missing_or_reserved_field_layouts(
    fields: tuple[SchemaEnvelopeField, ...],
) -> None:
    response = JsonSchemaEnvelope(decode_definition({}), fields)
    pipe = EncodePipe.get(response).encode_definition()
    with pytest.raises(SchemaEnvelopeError, match="^Invalid provider JSON-schema envelope$"):
        pipe.assemble()
    assert pipe.container.document is None and response.fields is fields


@pytest.mark.parametrize("fault", ["field", "fields-list", "extension-name", "canonical-name"])
def test_typed_constructors_alone_do_not_admit_malformed_runtime_fields(
    fault: Literal["field", "fields-list", "extension-name", "canonical-name"],
) -> None:
    definition = decode_definition({})
    if fault == "canonical-name":
        canonical = JsonSchema(SchemaName("core"), definition)
        object.__setattr__(canonical, "name", None)
        with pytest.raises(SchemaEnvelopeError):
            encode(canonical)
        return
    extension = SchemaExtensionField("vendor", False)
    response = JsonSchemaEnvelope(definition, (SchemaDefinitionSlot(), extension))
    if fault == "extension-name":
        object.__setattr__(extension, "name", 1)
    elif fault == "fields-list":
        invalid_fields: list[SchemaEnvelopeField] = [SchemaDefinitionSlot()]
        object.__setattr__(response, "fields", invalid_fields)
    else:
        object.__setattr__(response, "fields", (SchemaDefinitionSlot(), "not-a-field"))
    with pytest.raises(SchemaEnvelopeError, match="^Invalid provider JSON-schema envelope$"):
        encode(response)


@pytest.mark.parametrize("cyclic", [False, True])
def test_encoding_validates_metadata_values_and_retains_no_partial_document(cyclic: bool) -> None:
    value: JsonValue = float("nan")
    if cyclic:
        loop: dict[str, JsonValue] = {}
        loop["self"] = loop
        value = loop
    response = JsonSchemaEnvelope(
        decode_definition({}), (SchemaDefinitionSlot(), SchemaNameField(value))
    )
    pipe = EncodePipe.get(response).encode_definition()
    with pytest.raises(SchemaEnvelopeError):
        pipe.assemble()
    assert pipe.container.document is None


def test_codec_preconditions_and_valid_mid_pipeline_handoffs() -> None:
    with pytest.raises(RuntimeError, match="requires input"):
        DecodePipe().admit_envelope()
    with pytest.raises(RuntimeError, match="admitted envelope"):
        DecodePipe().decode_definition()
    with pytest.raises(RuntimeError, match="admitted definition"):
        DecodePipe().classify()
    with pytest.raises(RuntimeError, match="classified response"):
        DecodePipe().materialize()
    with pytest.raises(RuntimeError, match="requires response"):
        EncodePipe().encode_definition()
    with pytest.raises(RuntimeError, match="encoded definition"):
        EncodePipe().assemble()
    with pytest.raises(RuntimeError, match="assembled document"):
        EncodePipe().materialize()
    pipe = DecodePipe.get({"schema": {}, "name": None}).admit_envelope()
    assert pipe.container.document is not None
    pipe.container.document["vendor"] = [False, None]
    response = pipe.decode_definition().classify().materialize()
    encoded = EncodePipe.get(response).encode_definition()
    assert encoded.container.definition == {} and encoded.container.document is None
    assert encoded.assemble().materialize() == {"schema": {}, "name": None, "vendor": [False, None]}


@pytest.mark.parametrize(
    ("definition", "raw", "expected"),
    [
        ({}, "null", None),
        ({"type": "array"}, "[true,1,null]", [True, 1, None]),
        ({"type": "string"}, '" — unchanged – "', " — unchanged – "),
        ({"type": "number"}, "1.5", 1.5),
        ({"type": "integer"}, "2", 2),
        ({"type": "boolean"}, "false", False),
        ({"type": "object"}, '{"speech":"ok"}', {"speech": "ok"}),
    ],
)
def test_generic_schema_roots_use_only_the_inner_definition(
    definition: dict[str, JsonValue], raw: str, expected: JsonValue
) -> None:
    document: dict[str, JsonValue] = {"strict": False, "schema": definition, "name": None}
    response = decode(document)
    output = parse(ParseInput(ProviderContent(raw), response))
    assert isinstance(output, ValueOutput)
    assert output.value == expected and type(output.value) is type(expected)
    assert output.checked_schema is response.definition
    assert encode(response) == document


@pytest.mark.parametrize("kind", ["llama_cpp", "deepseek"])
@pytest.mark.parametrize("name", ["missing", "null", "nontext"])
async def test_full_native_or_inner_fallback_retains_semantic_metadata_without_mutating_inputs(
    kind: Kind, name: Literal["missing", "null", "nontext"]
) -> None:
    case = fixture(kind, "schema", False)
    document: dict[str, JsonValue] = {
        "vendor": {"z": [False, None], "a": "ação"},
        "strict": False,
        "schema": deepcopy(case.schema),
    }
    if name != "missing":
        document["name"] = None if name == "null" else {"opaque": 1}
    before = deepcopy(document)
    response = decode(document)
    item = call_input(case)
    assert isinstance(item.request, Fresh)
    item = replace(item, request=replace(item.request, response=response))
    expected = deepcopy(case.body)
    if kind == "llama_cpp":
        expected["response_format"] = {"type": "json_schema", "json_schema": document}
    # DeepSeek's independently authored fixture already contains only the inner schema prose.
    sink = Sink()
    sent: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        assert (
            request.content
            == json.dumps(expected, ensure_ascii=False, separators=(",", ":")).encode()
        )
        assert [record.phase for record in sink.events] == ["pre_credentials", "pre_dispatch"]
        return httpx.Response(200, json=case.envelope)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await call(item, registry=Registry((case.provider,)), client=client, sink=sink)
        assert not client.is_closed
    assert len(sent) == result.recovery.attempt_count == 1
    admitted = result.exchange.admitted
    assert isinstance(admitted, ValueOutput) and admitted.value == {"speech": "ok"}
    for record in sink.events:
        semantic = record.request.response
        assert isinstance(semantic, SchemaEnvelopeEvidence)
        assert semantic.document == document and tuple(semantic.document) == tuple(document)
        assert record.request.body == expected
        assert record.request.effective_messages == case.effective
    assert document == before and encode(response) == before
    first, last = sink.events[0].request.response, sink.events[-1].request.response
    assert isinstance(first, SchemaEnvelopeEvidence) and isinstance(last, SchemaEnvelopeEvidence)
    first.document["vendor"] = "private evidence edit"
    assert last.document == before and encode(response) == before


async def test_private_evidence_sanitizes_metadata_values_nested_extras_and_extension_keys() -> (
    None
):
    case = fixture("deepseek", "schema", False)
    document: dict[str, JsonValue] = {
        "name": "name-fixture-api-key",
        "schema": {},
        "strict": {"secret": "strict-private", "keep": False},
        "fixture-api-key": {
            "api_key": "extension-private",
            "rows": [{"note": "fixture-api-key", "password": "nested-private"}],
        },
    }
    before = deepcopy(document)
    response = decode(document)
    item = call_input(case)
    assert isinstance(item.request, Fresh)
    item = replace(item, request=replace(item.request, response=response))
    sink = Sink()
    expected_metadata: dict[str, JsonValue] = {
        "name": "name-[REDACTED]",
        "schema": {},
        "strict": {"secret": "[REDACTED]", "keep": False},
        "[REDACTED]": {
            "api_key": "[REDACTED]",
            "rows": [{"note": "[REDACTED]", "password": "[REDACTED]"}],
        },
    }

    def handle(request: httpx.Request) -> httpx.Response:
        assert b'"response_format":{"type":"json_object"}' in request.content
        assert (
            b"strict-private" not in request.content and b"extension-private" not in request.content
        )
        return httpx.Response(200, json=case.envelope)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        await call(item, registry=Registry((case.provider,)), client=client, sink=sink)
    assert len(sink.events) == 3
    for record in sink.events:
        semantic = record.request.response
        assert (
            isinstance(semantic, SchemaEnvelopeEvidence) and semantic.document == expected_metadata
        )
        saved = json.dumps(semantic.document) + json.dumps(record.request.body)
        assert all(
            secret not in saved
            for secret in (
                "fixture-api-key",
                "strict-private",
                "extension-private",
                "nested-private",
            )
        )
    assert document == before and encode(response) == before
