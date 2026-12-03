"""Inverse plugin delta: round trips with the forward delta, conflicts, root refusal."""

from copy import deepcopy

import pytest

from backend_logic.sessions.compaction.checkpoint.contracts import PluginDelta
from backend_logic.sessions.compaction.prepare.plugin_delta import run as forward
from backend_logic.sessions.compaction.prepare.plugin_delta.contracts import Input as Forward
from backend_logic.sessions.compaction.restore.plugin_delta import run as inverting
from backend_logic.sessions.compaction.restore.plugin_delta.contracts import Input
from backend_logic.sessions.state.extensions import PluginDocuments
from backend_logic.storage.files import JsonValue

BEFORE: dict[str, JsonValue] = {"alpha": {"k": 1, "nested": {"a": "x"}}, "beta": [1, 2]}
AFTER: dict[str, JsonValue] = {
    "alpha": {"k": 2, "nested": {}},
    "beta": [1, 2, 3],
    "gamma/x": {"~tilde": True},
}


def delta() -> list[PluginDelta]:
    return forward.run(Forward(PluginDocuments(deepcopy(BEFORE)), PluginDocuments(deepcopy(AFTER))))


def test_inverting_the_forward_delta_restores_the_before_documents() -> None:
    current = PluginDocuments(deepcopy(AFTER))
    out = inverting.run(Input(current, delta()))
    assert out.conflicts == {}
    assert out.restored.by_plugin == BEFORE
    # Neither the input documents nor the delta are mutated.
    assert current.by_plugin == AFTER


def test_a_later_change_is_a_conflict_kept_at_its_current_value() -> None:
    current: dict[str, JsonValue] = deepcopy(AFTER)
    alpha = current["alpha"]
    assert isinstance(alpha, dict)
    alpha["k"] = 3
    del current["gamma/x"]
    out = inverting.run(Input(PluginDocuments(current), delta()))
    # The owner is the UNESCAPED first segment (the plugin id), the pointer stays escaped.
    assert out.conflicts == {"alpha": ["/alpha/k"], "gamma/x": ["/gamma~1x"]}
    restored = out.restored.by_plugin["alpha"]
    assert isinstance(restored, dict)
    assert restored["k"] == 3 and restored["nested"] == {"a": "x"}
    assert out.restored.by_plugin["beta"] == [1, 2]


def test_type_only_change_is_a_conflict() -> None:
    # Source `!=` would call 2.0 equal to 2 and silently revert the plugin's write.
    current: dict[str, JsonValue] = deepcopy(AFTER)
    alpha = current["alpha"]
    assert isinstance(alpha, dict)
    alpha["k"] = 2.0
    out = inverting.run(Input(PluginDocuments(current), delta()))
    assert out.conflicts == {"alpha": ["/alpha/k"]}


def test_root_pointer_and_malformed_pointer_are_refused() -> None:
    root = [PluginDelta("/", True, 1, True, 2)]
    with pytest.raises(ValueError, match="root"):
        inverting.run(Input(PluginDocuments({"": 2}), root))
    with pytest.raises(ValueError, match="pointer"):
        inverting.run(Input(PluginDocuments({}), [PluginDelta("alpha", True, 1, True, 2)]))
