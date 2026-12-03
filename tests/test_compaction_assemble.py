"""Compaction assembly (runner.py 3479..3535) against the sealed S18 observations.

Numbers are transcribed from segment18-result-05.json, SHA256
035b1e0714e5722f6dc3f26a94273d2ce08e3b7c40a4e4f514acd6d28ec987e5 (16 cases, 0 requests),
cases 1, 2, 3, 4, 6 and 14. Ten single-record turns, keep 5: cutoff 6, evicted 5, base
revision 7. The Source counted flat records; here every record sits in an input, so the
counts are `HistoryRecord`s. The hook, the clock and publication are outside this segment.
The history wire is a fake: the real codec is an unresolved skeleton stage.
No Source imports, execution, helpers or runtime paths are needed by tests.
"""

import hashlib
import json
from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace

import pytest
from turn_publication_fakes import publication_case

from backend_logic.llm.estimate.contracts import EstimatedTokens
from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.sessions.compaction.history.partition import run as partitioning
from backend_logic.sessions.compaction.history.partition.contracts import (
    Input as PartitionInput,
)
from backend_logic.sessions.compaction.history.partition.contracts import Partition
from backend_logic.sessions.compaction.prepare.assemble import run as assembling
from backend_logic.sessions.compaction.prepare.assemble.contracts import (
    Assembled,
    Before,
    Binding,
    Draft,
    Input,
)
from backend_logic.sessions.compaction.prepare.assemble.pipeline import Pipe
from backend_logic.sessions.compaction.prepare.contracts import Compacted, Trigger
from backend_logic.sessions.compaction.prepare.retention.contracts import Pressure
from backend_logic.sessions.state.extensions import PluginDocuments
from backend_logic.sessions.state.history import InputHistory
from backend_logic.sessions.state.history_encode.contracts import HistoryImage
from backend_logic.storage.files import JsonValue

CREATED = "2026-11-05T08:21:12.729416+00:00"
PLUGINS: dict[str, JsonValue] = {"alpha": {"k": 1, "nested": {"a": "x"}}, "beta": [1, 2]}


def wire(history: InputHistory) -> bytes:
    """Stand-in canonical wire; hashes below are recomputed from the same literal text."""
    body = [[item.turn_number, [rec.content for rec in item.records]] for item in history.inputs]
    text = json.dumps([history.compacted_through, body], sort_keys=True, separators=(",", ":"))
    return text.encode()


def encode(history: InputHistory) -> HistoryImage:
    return HistoryImage(wire(history))


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def history(turns: int, per_turn: int = 1) -> InputHistory:
    template = publication_case("assemble", compacted=False).initial.candidate.history.inputs[0]
    inputs = []
    for turn in range(1, turns + 1):
        item = replace(deepcopy(template), turn_number=turn, records=[])
        for index in range(per_turn):
            record = deepcopy(template.records[0])
            record.content = f"turn {turn} record {index}"
            item.records.append(record)
        inputs.append(item)
    return InputHistory(0, inputs)


def partition_of(source: InputHistory, keep: int = 5) -> Partition:
    out = partitioning.run(PartitionInput(source, keep))
    assert isinstance(out, Partition)
    return out


def binding(
    trigger: Trigger = "manual", parent: str | None = None, depth: int = 0, number: int = 1
) -> Binding:
    return Binding(f"c{number:06d}", parent, trigger, CREATED, 7, depth)


def build(
    *,
    source: InputHistory | None = None,
    draft_history: InputHistory | None = None,
    draft_plugins: dict[str, JsonValue] | None = None,
    bound: Binding | None = None,
    pressure: Pressure | None = None,
) -> Input:
    source = source if source is not None else history(10)
    part = partition_of(source)
    return Input(
        bound or binding(),
        Before(source, "OLD", PluginDocuments(deepcopy(PLUGINS))),
        part,
        Draft(
            draft_history if draft_history is not None else deepcopy(part.kept),
            "NEW SUMMARY",
            PluginDocuments(deepcopy(PLUGINS if draft_plugins is None else draft_plugins)),
        ),
        pressure,
        TokenCount(8192),
    )


def compacted(
    trigger: Trigger,
    ident: str,
    kept: int,
    depth: int,
    evicted: int = 5,
    pressure: Pressure | None = None,
) -> Compacted:
    return Compacted(
        trigger,
        ident,
        6,
        evicted,
        kept,
        pressure.estimated_context if pressure else None,
        pressure.threshold if pressure else None,
        TokenCount(8192),
        depth,
    )


def test_actual_s18_case1_plain_manual() -> None:
    out = assembling.run(build(), encode=encode)
    assert out.result == compacted("manual", "c000001", 5, 1)
    entry = out.state.entry
    assert (entry.checkpoint_id, entry.parent_id, entry.trigger, entry.created_at) == (
        "c000001",
        None,
        "manual",
        CREATED,
    )
    assert (entry.cutoff_turn_number, entry.max_turn_number, entry.committed_revision) == (6, 10, 8)
    assert out.state.checkpoint.plugin_state_delta == []


def test_actual_s18_case2_parent_is_the_top_of_the_stack() -> None:
    out = assembling.run(build(bound=binding(parent="c000002", depth=2, number=3)), encode=encode)
    assert out.result == compacted("manual", "c000003", 5, 3)
    assert out.state.entry.parent_id == out.state.checkpoint.parent_id == "c000002"
    assert out.state.entry.committed_revision == 8


def test_actual_s18_case3_automatic_carries_the_measurement() -> None:
    measured = Pressure(EstimatedTokens(120), TokenCount(100))
    out = assembling.run(build(bound=binding("automatic"), pressure=measured), encode=encode)
    assert out.result == compacted("automatic", "c000001", 5, 1, pressure=measured)
    assert out.state.entry.trigger == out.state.checkpoint.trigger == "automatic"


def test_actual_s18_case4_a_shortened_draft_with_plugin_changes() -> None:
    source = history(10)
    kept = InputHistory(8, deepcopy(source.inputs[8:]))
    after: dict[str, JsonValue] = {"alpha": {"k": 2, "nested": {"a": "x"}}, "gamma": {"a": True}}
    out = assembling.run(
        build(source=source, draft_history=kept, draft_plugins=after), encode=encode
    )
    assert out.result == compacted("manual", "c000001", 2, 1)
    assert len(out.state.checkpoint.plugin_state_delta) == 3
    # The cutoff and the maximum describe the compaction, not what the draft kept.
    assert (out.state.checkpoint.cutoff_turn_number, out.state.checkpoint.max_turn_number) == (
        6,
        10,
    )
    assert out.state.checkpoint.after_history_hash == digest(wire(kept))


def test_actual_s18_case6_an_empty_draft_keeps_the_turn_counter() -> None:
    emptied = InputHistory(10, [])
    out = assembling.run(build(draft_history=emptied, draft_plugins={}), encode=encode)
    assert out.result == compacted("manual", "c000001", 0, 1)
    assert len(out.state.checkpoint.plugin_state_delta) == 2
    assert out.state.history.current_turn_number == 10


def test_actual_s18_case14_two_records_per_turn_count_records() -> None:
    out = assembling.run(build(source=history(10, per_turn=2)), encode=encode)
    assert out.result == compacted("manual", "c000001", 10, 1, evicted=10)


def test_checkpoint_hashes_use_the_wire_and_the_json_text_of_the_summary() -> None:
    source = history(10)
    out = assembling.run(build(source=source), encode=encode)
    checkpoint = out.state.checkpoint
    assert checkpoint.before_history_hash == digest(wire(source))
    assert checkpoint.after_history_hash == digest(wire(out.state.history))
    assert checkpoint.before_story_summary == "OLD"
    assert checkpoint.before_story_summary_hash == digest(b'"OLD"')
    assert checkpoint.after_story_summary_hash == digest(b'"NEW SUMMARY"')
    assert (checkpoint.schema_version, checkpoint.base_revision) == (5, 7)


def test_summary_hash_keeps_unicode_unescaped() -> None:
    inputs = build()
    inputs = replace(inputs, before=replace(inputs.before, story_summary="café — 日本"))
    out = assembling.run(inputs, encode=encode)
    assert out.state.checkpoint.before_story_summary_hash == digest('"café — 日本"'.encode())


def test_checkpoint_keeps_the_whole_prior_history_detached() -> None:
    source = history(10)
    inputs = build(source=source)
    out = assembling.run(inputs, encode=encode)
    saved = out.state.checkpoint.before_history
    assert wire(saved) == wire(source) and saved is not source
    assert saved.inputs[0] is not source.inputs[0]
    inputs.draft.history.inputs[0].records[0].content = "changed later"
    inputs.draft.plugins.by_plugin["alpha"] = "changed later"
    assert out.state.history.inputs[0].records[0].content != "changed later"
    assert out.state.plugin_state.by_plugin["alpha"] != "changed later"


def test_state_and_entry_are_independent_of_the_inputs_and_unchanged_by_assembly() -> None:
    inputs = build()
    before = (wire(inputs.before.history), deepcopy(inputs.before.plugins.by_plugin))
    assembling.run(inputs, encode=encode)
    assert (wire(inputs.before.history), inputs.before.plugins.by_plugin) == before


def moved_counter(i: Input) -> Input:
    return replace(i, draft=Draft(history(9), "S", i.draft.plugins))


def restored_eviction(i: Input) -> Input:
    resurrected = InputHistory(4, deepcopy(i.before.history.inputs[4:]))
    return replace(i, draft=Draft(resurrected, "S", i.draft.plugins))


def foreign_partition(i: Input) -> Input:
    return replace(i, partition=partition_of(history(12)))


def negative_revision(i: Input) -> Input:
    return replace(i, binding=replace(i.binding, base_revision=-1))


def empty_id(i: Input) -> Input:
    return replace(i, binding=replace(i.binding, checkpoint_id=""))


def parent_without_stack(i: Input) -> Input:
    return replace(i, binding=binding(parent="c000009"))


def stack_without_parent(i: Input) -> Input:
    return replace(i, binding=binding(depth=1))


@pytest.mark.parametrize(
    ("mutate", "message"),
    (
        (moved_counter, "turn number"),
        (restored_eviction, "restore evicted"),
        (foreign_partition, "does not belong"),
        (negative_revision, "nonnegative"),
        (empty_id, "checkpoint id"),
        (parent_without_stack, "parent"),
        (stack_without_parent, "parent"),
    ),
)
def test_unpublishable_drafts_are_refused(mutate: Callable[[Input], Input], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        assembling.run(mutate(build()), encode=encode)


def test_a_non_text_summary_is_refused_not_coerced() -> None:
    inputs = build()
    object.__setattr__(inputs.draft, "story_summary", 5)
    with pytest.raises(TypeError, match="text"):
        assembling.run(inputs, encode=encode)


def test_a_partition_without_a_retained_suffix_is_refused() -> None:
    source = history(10)
    inputs = build(source=source)
    whole = Partition(11, 10, deepcopy(source.inputs), InputHistory(10, []))
    with pytest.raises(ValueError, match="retain"):
        assembling.run(replace(inputs, partition=whole), encode=encode)


def test_stages_refuse_to_run_out_of_order() -> None:
    pipe = Pipe.get(build())
    with pytest.raises(RuntimeError, match="confirmed"):
        pipe.diff_plugins()
    with pytest.raises(RuntimeError, match="difference"):
        pipe.hash_states(encode)
    with pytest.raises(RuntimeError, match="checksums"):
        pipe.bind()
    with pytest.raises(RuntimeError, match="completed"):
        pipe.materialize()


def test_result_is_the_assembled_record() -> None:
    assert isinstance(assembling.run(build(), encode=encode), Assembled)
