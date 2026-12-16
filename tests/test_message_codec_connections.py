"""External message codecs and Recorded coherence against authored wire goldens."""

from copy import deepcopy

import pytest

from backend_logic.llm.request.contracts import (
    ContentField,
    ExtensionField,
    Message,
    MessageError,
    PromptMessage,
    RoleField,
    WireMessage,
)
from backend_logic.llm.request.messages.decode.pipeline import Pipe as DecodePipe
from backend_logic.llm.request.messages.decode.run import run as decode
from backend_logic.llm.request.messages.encode.pipeline import Pipe as EncodePipe
from backend_logic.llm.request.messages.encode.run import run as encode
from backend_logic.llm.request.messages.verify.contracts import Input
from backend_logic.llm.request.messages.verify.pipeline import Pipe as VerifyPipe
from backend_logic.llm.request.messages.verify.run import run as verify
from backend_logic.storage.files import JsonValue


@pytest.mark.parametrize("role", ["system", "developer", "user", "assistant"])
def test_only_canonical_ordered_text_objects_use_textual_form(role: str) -> None:
    source: list[JsonValue] = [{"role": role, "content": "é"}]
    result = decode(source)
    assert len(result) == 1 and isinstance(result[0], Message)
    assert result[0].role == role and result[0].content == "é"
    assert encode(result) == ({"role": role, "content": "é"},)


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        ({}, WireMessage(())),
        ({"role": "user"}, WireMessage((RoleField("user"),))),
        ({"content": None}, WireMessage((ContentField(None),))),
        ({"role": None, "content": "x"}, WireMessage((RoleField(None), ContentField("x")))),
        ({"role": 17}, WireMessage((RoleField(17),))),
        (
            {"content": "x", "role": "user"},
            WireMessage((ContentField("x"), RoleField("user"))),
        ),
        (
            {"role": "tool", "content": None, "tool_call_id": "c7"},
            WireMessage(
                (RoleField("tool"), ContentField(None), ExtensionField("tool_call_id", "c7"))
            ),
        ),
        (
            {"role": "vendor-step", "content": [True, None], "model": "message-only"},
            WireMessage(
                (
                    RoleField("vendor-step"),
                    ContentField([True, None]),
                    ExtensionField("model", "message-only"),
                )
            ),
        ),
        (
            {"role": "system", "content": "B", "opaque": {"role": "tool", "content": 3}},
            WireMessage(
                (
                    RoleField("system"),
                    ContentField("B"),
                    ExtensionField("opaque", {"role": "tool", "content": 3}),
                )
            ),
        ),
        (
            {"Role": "system", "Content": False},
            WireMessage((ExtensionField("Role", "system"), ExtensionField("Content", False))),
        ),
    ],
)
def test_wire_form_preserves_absence_null_roles_blocks_extras_and_order(
    document: dict[str, JsonValue], expected: WireMessage
) -> None:
    before = deepcopy(document)
    decoded = decode([document])
    assert decoded == (expected,)
    encoded = encode(decoded)
    assert encoded == (before,)
    assert list(encoded[0]) == list(before)
    assert document == before


def test_empty_low_level_collection_does_not_invent_sdk_nonempty_requirement() -> None:
    assert decode([]) == () and encode(()) == ()
    verify(Input((), []))


def test_copies_are_per_message_and_detached_from_both_input_and_encoded_output() -> None:
    nested: list[JsonValue] = [True, {"n": 1.5}]
    document: dict[str, JsonValue] = {"role": "vendor", "content": nested, "extra": nested}
    pipe = DecodePipe.get([document, document]).admit_documents()
    admitted = pipe.container.documents
    assert admitted is not None
    assert admitted[0] is not admitted[1]
    assert admitted[0]["content"] is not nested
    assert admitted[0]["content"] is not admitted[1]["content"]
    assert admitted[0]["content"] is admitted[0]["extra"]
    messages = pipe.classify().materialize()
    encoded = encode(messages)
    first_content = encoded[0]["content"]
    assert first_content is encoded[0]["extra"]
    assert isinstance(first_content, list)
    first_content.append("observer change")
    assert encode(messages)[0]["content"] == [True, {"n": 1.5}]
    assert encoded[1]["content"] == nested
    nested.append("caller change")
    assert encode(messages)[0]["content"] == [True, {"n": 1.5}]


@pytest.mark.parametrize("incoming", [None, False, 4, "x", {}, [None], [17], ["x"], [[]]])
def test_decode_rejects_nonarray_or_nonobject_items_before_publishing(incoming: JsonValue) -> None:
    pipe = DecodePipe.get(incoming)
    with pytest.raises(
        MessageError, match="^Invalid provider message data or instruction content$"
    ):
        pipe.admit_documents()
    assert pipe.container.documents is None and pipe.container.messages is None


@pytest.mark.parametrize("number", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_values_fail_in_contents_extensions_and_unrepresented_wire(number: float) -> None:
    with pytest.raises(MessageError):
        decode([{"role": "user", "content": {"nested": [number]}}])
    with pytest.raises(MessageError):
        encode((WireMessage((ExtensionField("opaque", number),)),))
    with pytest.raises(MessageError):
        verify(Input((Message("user", "x"),), [{"role": "user", "content": "x", "extra": number}]))


def test_cycles_rejected_but_shared_acyclic_json_is_legal() -> None:
    array: list[JsonValue] = []
    array.append(array)
    obj: dict[str, JsonValue] = {}
    obj["self"] = obj
    for cyclic in (array, obj):
        with pytest.raises(MessageError):
            decode([{"content": cyclic}])
        with pytest.raises(MessageError):
            encode((WireMessage((ContentField(cyclic),)),))
        with pytest.raises(MessageError):
            verify(Input((WireMessage(()),), [{"opaque": cyclic}]))
    shared: list[JsonValue] = [1, None]
    source: list[JsonValue] = [{"a": shared, "b": shared}]
    assert encode(decode(source)) == ({"a": [1, None], "b": [1, None]},)


@pytest.mark.parametrize(
    "message",
    [
        WireMessage((RoleField("user"), RoleField("assistant"))),
        WireMessage((ContentField(None), ContentField(""))),
        WireMessage((ExtensionField("x", 1), ExtensionField("x", 2))),
        WireMessage((ExtensionField("role", "user"),)),
        WireMessage((ExtensionField("content", "x"),)),
    ],
)
def test_encode_rejects_duplicate_or_misclassified_field_names(message: WireMessage) -> None:
    pipe = EncodePipe.get((message,))
    with pytest.raises(MessageError):
        pipe.serialize()
    assert pipe.container.documents is None


@pytest.mark.parametrize("field,value", [("role", "tool"), ("content", None), ("content", [True])])
def test_malformed_textual_record_is_not_reinterpreted_as_wire(
    field: str, value: JsonValue
) -> None:
    message = Message("user", "x")
    object.__setattr__(message, field, value)
    with pytest.raises(MessageError):
        encode((message,))


def test_malformed_extension_name_and_nonserializable_values_fail_fixed() -> None:
    extension = ExtensionField("valid", "private")
    object.__setattr__(extension, "name", 7)
    with pytest.raises(MessageError):
        encode((WireMessage((extension,)),))
    content = ContentField(None)
    object.__setattr__(content, "value", object())
    with pytest.raises(MessageError):
        encode((WireMessage((content,)),))
    pipe = DecodePipe.get([])
    unsupported: list[dict[str, object]] = [{"content": object()}]
    object.__setattr__(pipe.container, "input", unsupported)
    with pytest.raises(MessageError):
        pipe.admit_documents()
    nonstring_key: list[dict[int, str]] = [{7: "private"}]
    object.__setattr__(pipe.container, "input", nonstring_key)
    with pytest.raises(MessageError):
        pipe.admit_documents()


def test_deep_finite_json_does_not_gain_an_invented_recursion_window() -> None:
    nested: JsonValue = "leaf"
    for _ in range(1200):
        nested = [nested]
    messages = decode([{"content": nested}])
    output = encode(messages)
    verify(Input(messages, list(output)))
    value = output[0]["content"]
    for _ in range(1200):
        assert isinstance(value, list) and len(value) == 1
        value = value[0]
    assert value == "leaf"


def test_verification_allows_only_unrepresented_extensions_without_rebuilding_wire() -> None:
    messages: tuple[PromptMessage, ...] = (
        WireMessage(
            (
                ContentField({"b": [2, 1], "a": True}),
                RoleField("vendor"),
                ExtensionField("name", "n"),
            )
        ),
    )
    wire: list[JsonValue] = [
        {
            "name": "n",
            "role": "vendor",
            "content": {"a": True, "b": [2, 1]},
            "opaque": {"keep": None},
        }
    ]
    before = deepcopy(wire)
    verify(Input(messages, wire))
    assert wire == before and isinstance(wire[0], dict)
    assert list(wire[0]) == ["name", "role", "content", "opaque"]


@pytest.mark.parametrize(
    "wire",
    [
        [],
        [None],
        [{"role": "user"}],
        [{"role": "user", "content": None}],
        [{"role": "assistant", "content": "x"}],
        [{"role": "user", "content": "changed"}],
        [{"role": "user", "content": "x"}, {}],
    ],
)
def test_verification_rejects_count_known_field_presence_or_value_mismatch(wire: JsonValue) -> None:
    pipe = VerifyPipe.get(Input((Message("user", "x"),), wire)).declare()
    with pytest.raises(MessageError):
        pipe.check()
    assert not pipe.container.checked


@pytest.mark.parametrize("field", ["role", "content"])
def test_absent_known_field_is_not_null_or_wire_only_extension(field: str) -> None:
    with pytest.raises(MessageError):
        verify(Input((WireMessage(()),), [{field: None}]))
    message = (
        WireMessage((RoleField(None),)) if field == "role" else WireMessage((ContentField(None),))
    )
    with pytest.raises(MessageError):
        verify(Input((message,), [{}]))


@pytest.mark.parametrize(
    "declared,wire_value",
    [(True, 1), (1, True), (1, 1.0), (1.0, 1), ({"k": [False]}, {"k": [0]}), ([1, 2], [2, 1])],
)
def test_recursive_equality_preserves_scalar_types_and_array_order(
    declared: JsonValue, wire_value: JsonValue
) -> None:
    messages = (WireMessage((ExtensionField("opaque", declared),)),)
    with pytest.raises(MessageError):
        verify(Input(messages, [{"opaque": wire_value}]))
    with pytest.raises(MessageError):
        verify(Input(messages, [{}]))


def test_pipeline_preconditions_do_not_publish_default_results() -> None:
    decoder, encoder, verifier = DecodePipe(), EncodePipe(), VerifyPipe()
    with pytest.raises(RuntimeError):
        decoder.admit_documents()
    with pytest.raises(RuntimeError):
        decoder.classify()
    with pytest.raises(RuntimeError):
        encoder.serialize()
    with pytest.raises(RuntimeError):
        verifier.check()
    assert decoder.container.messages is None and encoder.container.documents is None
    assert not verifier.container.checked
