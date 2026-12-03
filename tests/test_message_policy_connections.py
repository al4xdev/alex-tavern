"""Source client107-120 goldens across real wire codecs and instruction policy."""

from copy import deepcopy

import pytest

from backend_logic.llm.request.contracts import MessageError, PromptMessage
from backend_logic.llm.request.messages.decode.run import run as decode
from backend_logic.llm.request.messages.encode.run import run as encode
from backend_logic.llm.request.messages.policy.contracts import Input
from backend_logic.llm.request.messages.policy.pipeline import Pipe
from backend_logic.llm.request.messages.policy.run import run
from backend_logic.storage.files import JsonValue


@pytest.mark.parametrize(
    ("incoming", "expected"),
    [
        ([], [{"role": "system", "content": "- Policy"}]),
        (
            [{"role": "developer", "content": "D"}, {"role": "tool", "content": None}],
            [
                {"role": "system", "content": "- Policy"},
                {"role": "developer", "content": "D"},
                {"role": "tool", "content": None},
            ],
        ),
        (
            [{"Role": "system", "Content": "B"}, {}],
            [{"role": "system", "content": "- Policy"}, {"Role": "system", "Content": "B"}, {}],
        ),
        (
            [{"content": "A  \n", "name": "n", "role": "system", "opaque": [True, None]}],
            [{"content": "A\n- Policy", "name": "n", "role": "system", "opaque": [True, None]}],
        ),
        (
            [{"role": "system", "name": "n"}],
            [{"role": "system", "name": "n", "content": "\n- Policy"}],
        ),
        (
            [{"role": "system", "content": "B\n- Policy  \n"}],
            [{"role": "system", "content": "B\n- Policy  \n"}],
        ),
        (
            [{"role": "system", "content": "- Policy"}],
            [{"role": "system", "content": "- Policy\n- Policy"}],
        ),
        (
            [{"role": "system", "content": ["\n- Policy"]}],
            [{"role": "system", "content": ["\n- Policy"]}],
        ),
        (
            [{"role": "system", "content": {"\n- Policy": False}}],
            [{"role": "system", "content": {"\n- Policy": False}}],
        ),
        (
            [
                {"role": "system", "content": "A"},
                {"role": "system", "content": None},
                {"role": "system", "content": []},
            ],
            [
                {"role": "system", "content": "A\n- Policy"},
                {"role": "system", "content": None},
                {"role": "system", "content": []},
            ],
        ),
    ],
)
def test_first_system_policy_preserves_source_values_and_key_order(
    incoming: list[JsonValue], expected: list[JsonValue]
) -> None:
    before = deepcopy(incoming)
    messages = decode(incoming)
    result = run(Input(messages, "\n- Policy"))
    documents = encode(result)
    assert list(documents) == expected
    for document, golden in zip(documents, expected, strict=True):
        assert isinstance(golden, dict)
        assert list(document) == list(golden)
    assert incoming == before
    assert encode(messages) == tuple(before)


@pytest.mark.parametrize("content", [None, False, True, 0, 1.5, [], {}, ["other"], {"other": 1}])
def test_first_system_invalid_content_fails_without_coercion_or_partial_output(
    content: JsonValue,
) -> None:
    original: list[JsonValue] = [{"role": "system", "content": content, "opaque": "private"}]
    messages = decode(original)
    before = deepcopy(messages)
    pipe = Pipe.get(Input(messages, "\n- Policy")).detach()
    with pytest.raises(
        MessageError, match="^Invalid provider message data or instruction content$"
    ):
        pipe.instruct()
    assert not pipe.container.applied and pipe.container.messages is None
    assert messages == before
    assert pipe.container.documents == original


def test_policy_only_changes_first_occurrence_of_aliased_source_message() -> None:
    message: dict[str, JsonValue] = {"role": "system", "content": "A", "extra": [1]}
    incoming: list[JsonValue] = [message, message]
    result = run(Input(decode(incoming), "\n- Policy"))
    assert encode(result) == (
        {"role": "system", "content": "A\n- Policy", "extra": [1]},
        {"role": "system", "content": "A", "extra": [1]},
    )
    assert message == {"role": "system", "content": "A", "extra": [1]}


def test_instruction_block_is_literal_and_new_fresh_is_not_universally_idempotent() -> None:
    punctuation = (
        "Do not use Unicode em dash (U+2014) or en dash (U+2013) anywhere in your writing; "
        "use commas, periods, or parentheses instead."
    )
    instruction = "\n- " + punctuation
    source: tuple[PromptMessage, ...] = decode([{"role": "user", "content": "é"}])
    first = run(Input(source, instruction))
    second = run(Input(first, instruction))
    assert encode(first)[0] == {"role": "system", "content": "- " + punctuation}
    assert encode(second)[0] == {"role": "system", "content": "- " + punctuation + instruction}
    assert encode(run(Input(source, instruction))) == encode(first)
    assert "Always respond" not in str(encode(first))


def test_language_block_membership_is_not_individual_rule_deduplication() -> None:
    instruction = "\n- Always respond and write in French.\n- Policy"
    source = decode([{"role": "system", "content": "B\n- Policy"}])
    result = run(Input(source, instruction))
    assert encode(result) == ({"role": "system", "content": "B\n- Policy" + instruction},)


def test_policy_preconditions_are_not_successful_empty_defaults() -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError, match="requires input"):
        pipe.detach()
    with pytest.raises(RuntimeError, match="require detached"):
        pipe.instruct()
    with pytest.raises(RuntimeError, match="requires applied"):
        pipe.classify()
    with pytest.raises(RuntimeError, match="requires classified"):
        pipe.materialize()
