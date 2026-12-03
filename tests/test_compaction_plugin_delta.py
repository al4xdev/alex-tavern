"""Plugin document difference (compaction.py 126..177) and the S18 sealed deltas.

Cases 4 and 6 are transcribed from segment18-result-05.json, SHA256
035b1e0714e5722f6dc3f26a94273d2ce08e3b7c40a4e4f514acd6d28ec987e5 (16 cases, 0 requests).
Declared divergences from the Source: equality is type-strict (the Source's `!=` made 1, 1.0
and True one value), and non-JSON documents are rejected (the Source copied a `set`, case 12a).
No Source imports, execution or helpers are needed by tests.
"""

from copy import deepcopy

import pytest

from backend_logic.sessions.compaction.checkpoint.contracts import PluginDelta
from backend_logic.sessions.compaction.prepare.plugin_delta import run as diffing
from backend_logic.sessions.compaction.prepare.plugin_delta.contracts import Input
from backend_logic.sessions.compaction.prepare.plugin_delta.pipeline import Pipe
from backend_logic.sessions.state.extensions import PluginDocuments
from backend_logic.storage.files import JsonValue

BEFORE: dict[str, JsonValue] = {"alpha": {"k": 1, "nested": {"a": "x"}}, "beta": [1, 2]}


def documents(value: dict[str, JsonValue]) -> PluginDocuments:
    return PluginDocuments(deepcopy(value))


def diff(before: dict[str, JsonValue], after: dict[str, JsonValue]) -> list[PluginDelta]:
    return diffing.run(Input(documents(before), documents(after)))


def test_actual_s18_case4_mutation_orders_by_key_and_marks_existence() -> None:
    after: dict[str, JsonValue] = {
        "alpha": {"k": 2, "nested": {"a": "x"}},
        "gamma": {"added": True},
    }
    assert diff(BEFORE, after) == [
        PluginDelta("/alpha/k", True, 1, True, 2),
        PluginDelta("/beta", True, [1, 2], False, None),
        PluginDelta("/gamma", False, None, True, {"added": True}),
    ]


def test_actual_s18_case6_replacing_everything_is_two_removals() -> None:
    assert diff(BEFORE, {}) == [
        PluginDelta("/alpha", True, {"k": 1, "nested": {"a": "x"}}, False, None),
        PluginDelta("/beta", True, [1, 2], False, None),
    ]


def test_actual_s18_unchanged_documents_have_no_delta() -> None:
    assert diff(BEFORE, BEFORE) == []


def test_pointer_escapes_tilde_and_slash_in_that_order() -> None:
    after: dict[str, JsonValue] = {"a/b": {"c~d": 1}}
    assert diff({"a/b": {"c~d": 0}}, after) == [PluginDelta("/a~1b/c~0d", True, 0, True, 1)]


@pytest.mark.parametrize(
    ("before", "after"),
    ((1, True), (1, 1.0), (0, False), ("1", 1), ([1], [True]), ({"x": 1}, {"x": 1.0})),
)
def test_equal_in_python_but_different_in_json_is_a_change(
    before: JsonValue, after: JsonValue
) -> None:
    assert len(diff({"p": before}, {"p": after})) == 1


def test_dict_replaced_by_scalar_is_one_leaf_replacement() -> None:
    assert diff({"p": {"a": 1}}, {"p": 5}) == [PluginDelta("/p", True, {"a": 1}, True, 5)]


def test_lists_are_leaves_not_walked() -> None:
    assert diff({"p": [1, 2]}, {"p": [1, 3]}) == [PluginDelta("/p", True, [1, 2], True, [1, 3])]


def test_output_is_detached_from_both_inputs() -> None:
    before, after = documents({"p": [1]}), documents({"p": [2]})
    deltas = diffing.run(Input(before, after))
    assert isinstance(deltas[0].before, list) and isinstance(deltas[0].after, list)
    deltas[0].before.append(9)
    deltas[0].after.append(9)
    assert before.by_plugin == {"p": [1]} and after.by_plugin == {"p": [2]}


@pytest.mark.parametrize("bad", (float("nan"), float("inf"), float("-inf")))
def test_non_finite_numbers_are_rejected(bad: float) -> None:
    with pytest.raises(ValueError, match="non-finite"):
        diff({"p": 1}, {"p": bad})


def test_non_json_value_is_rejected_by_type_without_echoing_it() -> None:
    broken = documents({"p": 1})
    object.__setattr__(broken, "by_plugin", {"alpha": {"secret", "values"}})
    with pytest.raises(TypeError) as caught:
        diffing.run(Input(documents({}), broken))
    assert "set" in str(caught.value) and "secret" not in str(caught.value)


def test_non_string_key_is_rejected() -> None:
    broken = documents({})
    object.__setattr__(broken, "by_plugin", {"alpha": {1: "x"}})
    with pytest.raises(TypeError, match="keys"):
        diffing.run(Input(documents({}), broken))


def test_stages_refuse_to_run_out_of_order() -> None:
    pipe = Pipe.get(Input(documents({}), documents({})))
    with pytest.raises(RuntimeError, match="confirmed"):
        pipe.diff()
    with pytest.raises(RuntimeError, match="computed"):
        pipe.materialize()
