"""Real grouped-input partition/admission/undo/restore; finite wire and domain leaves."""

import json
from copy import deepcopy
from dataclasses import replace
from typing import Literal

import pytest
from turn_publication_fakes import PublicationCase, publication_case

from backend_logic.sessions.compaction.history.partition import run as partitioning
from backend_logic.sessions.compaction.history.partition.contracts import Input as PartitionInput
from backend_logic.sessions.compaction.history.partition.contracts import NotNeeded, Partition
from backend_logic.sessions.compaction.history.restore import run as restoring
from backend_logic.sessions.compaction.history.restore.contracts import Input as RestoreInput
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.history import CompactionEntry, InputHistory, WatcherState
from backend_logic.sessions.state.history_encode.contracts import HistoryImage
from backend_logic.sessions.state.history_encode.pipeline import Pipe as HistoryPipe
from backend_logic.sessions.undo.prepare import run as undoing
from backend_logic.sessions.undo.prepare.contracts import Input as UndoInput
from backend_logic.sessions.undo.prepare.contracts import NoUndo, UndoDraft
from backend_logic.sessions.undo.prepare.pipeline import Pipe as UndoPipe
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId


def install_history_encoder(
    monkeypatch: pytest.MonkeyPatch,
    sample: PublicationCase,
) -> None:
    checkpoint = sample.initial.checkpoint
    document = sample.checkpoint_document
    assert checkpoint is not None and document is not None
    full_wire = sample.published.document["history"]
    assert isinstance(full_wire, dict)
    input_wires = full_wire["inputs"]
    assert isinstance(input_wires, list)
    prefix = InputHistory(1, deepcopy(sample.initial.candidate.history.inputs[:1]))
    prefix_wire: dict[str, JsonValue] = {"compacted_through": 1, "inputs": input_wires[:1]}
    fixtures: tuple[tuple[InputHistory, JsonValue], ...] = (
        (deepcopy(checkpoint.before_history), deepcopy(document["before_history"])),
        (prefix, deepcopy(prefix_wire)),
    )

    def encode(pipe: HistoryPipe) -> HistoryPipe:
        for history, wire in fixtures:
            if pipe.container.input == history:
                pipe.container.output = HistoryImage(
                    json.dumps(
                        wire,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode("utf-8")
                )
                return pipe
        raise AssertionError("Only the two complete known timeline wire fixtures are admitted")

    monkeypatch.setattr(HistoryPipe, "encode_current_timeline", encode)


def install_domain_restore(
    monkeypatch: pytest.MonkeyPatch,
    initial: UndoInput,
    prepared: SessionState,
    restored: SessionState,
) -> None:
    def restore(pipe: UndoPipe) -> UndoPipe:
        assert pipe.container.input == initial
        assert pipe.container.owned == initial.state.history.inputs[-1]
        assert pipe.container.candidate == prepared
        assert pipe.container.checkpoint_confirmed
        pipe.container.candidate = deepcopy(restored)
        pipe.container.domain_restored = True
        return pipe

    monkeypatch.setattr(UndoPipe, "restore_domain", restore)


def test_recordless_automatic_undo_restores_one_anchor_and_checkpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = publication_case("undo-empty", compacted=True, recordless=True)
    install_history_encoder(monkeypatch, sample)
    checkpoint = sample.initial.checkpoint
    assert checkpoint is not None
    state = sample.initial.candidate
    actor = ActorId("C1")
    state.characters[actor].body.name = "Later identity edit"
    state.characters[actor].body.outfit = "new coat"
    state.characters[actor].mind.current_mood = "anxious"
    state.watcher = WatcherState(1, -999, True)
    unchanged = deepcopy(state)
    prepared = deepcopy(state)
    prepared.history = deepcopy(checkpoint.before_history)
    prepared.story_summary = ""
    prepared.compaction_stack = []
    restored = deepcopy(prepared)
    restored.characters[actor].body.outfit = "coat"
    restored.characters[actor].mind.current_mood = "calm"
    restored.narrative_tick = 2
    restored.turns_since_injected_event = 0
    restored.character_perspectives = {}
    restored.watcher = WatcherState(0, -999, False)
    initial = UndoInput(state, checkpoint)
    install_domain_restore(monkeypatch, initial, prepared, restored)
    result = undoing.run(initial)
    assert isinstance(result, UndoDraft)
    assert result.candidate == restored and state == unchanged
    assert result.removed_turn_number == 3 and result.removed_records == 0
    assert result.candidate.history.current_turn_number == 2
    assert result.candidate.history.compacted_through == 0
    assert result.candidate.characters[actor].body.name == "Later identity edit"
    assert result.candidate.revision == state.revision  # Parent still owns commit/revision.
    result.candidate.history.inputs[0].before.scene.location = "detached"
    assert checkpoint.before_history.inputs[0].before.scene.location == "Harbor"


def test_manual_compaction_then_undo_keeps_clock_when_suffix_becomes_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = publication_case("manual-floor", compacted=False, recordless=True)
    state = sample.initial.candidate
    state.history = InputHistory(2, [state.history.inputs[-1]])
    state.revision = 5
    state.story_summary = "The first two inputs were summarized."
    state.compaction_stack = [CompactionEntry("manual", None, "manual", "now", 3, 3, 5)]
    prepared = deepcopy(state)
    prepared.history.inputs.clear()
    restored = deepcopy(prepared)
    restored.narrative_tick = 2
    restored.turns_since_injected_event = 0
    restored.character_perspectives = {}
    initial = UndoInput(state, None)
    install_domain_restore(monkeypatch, initial, prepared, restored)
    result = undoing.run(initial)
    assert isinstance(result, UndoDraft)
    assert result.candidate.history.inputs == []
    assert result.candidate.history.current_turn_number + 1 == 3  # Never restart at1.
    assert result.candidate.story_summary == state.story_summary
    assert result.candidate.compaction_stack == state.compaction_stack
    assert isinstance(undoing.run(UndoInput(result.candidate, None)), NoUndo)


def test_partition_counts_recordless_inputs_and_detaches_both_parts() -> None:
    sample = publication_case("partition", compacted=False, recordless=True)
    history = sample.initial.candidate.history
    partition = partitioning.run(PartitionInput(history, 1))
    assert isinstance(partition, Partition)
    assert (partition.cutoff_turn_number, partition.max_turn_number) == (3, 3)
    assert [item.turn_number for item in partition.evicted] == [1, 2]
    assert partition.kept.compacted_through == 2
    assert len(partition.kept.inputs) == 1 and partition.kept.inputs[0].records == []
    partition.kept.inputs[0].before.scene.location = "changed"
    partition.evicted[0].before.scene.location = "also changed"
    assert history.inputs[0].before.scene.location == "Harbor"
    assert history.inputs[-1].before.scene.location == "Harbor"
    assert isinstance(partitioning.run(PartitionInput(InputHistory(2, []), 1)), NotNeeded)


@pytest.mark.parametrize(
    "fault",
    [
        "none",
        "before-hash",
        "after-hash",
        "before-summary",
        "after-summary",
        "parent",
        "version",
        "range",
    ],
)
def test_restore_validates_actual_hashes_and_preserves_later_empty_inputs(
    monkeypatch: pytest.MonkeyPatch,
    fault: Literal[
        "none",
        "before-hash",
        "after-hash",
        "before-summary",
        "after-summary",
        "parent",
        "version",
        "range",
    ],
) -> None:
    sample = publication_case("restore", compacted=True, recordless=True)
    install_history_encoder(monkeypatch, sample)
    checkpoint = sample.initial.checkpoint
    assert checkpoint is not None
    entry = sample.initial.candidate.compaction_stack[-1]
    history = deepcopy(sample.initial.candidate.history)
    later = deepcopy(history.inputs[-1])
    later.turn_number = 4
    later.before.narrative_tick = 3
    later.automatic_compaction_checkpoint_id = None
    history.inputs.append(later)
    summary = sample.initial.candidate.story_summary
    parent = None
    if fault == "before-hash":
        checkpoint = replace(checkpoint, before_history_hash="wrong")
    elif fault == "after-hash":
        checkpoint = replace(checkpoint, after_history_hash="wrong")
    elif fault == "before-summary":
        checkpoint = replace(checkpoint, before_story_summary="changed")
    elif fault == "after-summary":
        summary = "changed"
    elif fault == "parent":
        parent = "unexpected-parent"
    elif fault == "version":
        checkpoint = replace(checkpoint, schema_version=2)
    elif fault == "range":
        checkpoint = replace(checkpoint, max_turn_number=99)
        entry = replace(entry, max_turn_number=99)
    initial = RestoreInput(history, summary, checkpoint, entry, parent)
    unchanged = deepcopy(initial)
    if fault != "none":
        with pytest.raises(ValueError):
            restoring.run(initial)
    else:
        result = restoring.run(initial)
        assert result.history.compacted_through == 0
        assert [item.turn_number for item in result.history.inputs] == [1, 2, 3, 4]
        assert [len(item.records) for item in result.history.inputs] == [1, 1, 0, 0]
        assert all(
            item.automatic_compaction_checkpoint_id is None for item in result.history.inputs
        )
        assert result.story_summary == "" and result.restored_records == 1
        assert result.preserved_through_turn == 4
        result.history.inputs[-1].before.scene.location = "detached"
    assert initial == unchanged


def test_schema36_checkpoint6_fixture_tags_preserve_history_hashes() -> None:
    sample = publication_case("schema-bump", compacted=True)
    checkpoint, document = sample.initial.checkpoint, sample.checkpoint_document
    assert checkpoint is not None and document is not None
    assert (
        sample.published.state.schema_version == sample.published.document["schema_version"] == 36
    )
    assert sample.before_document["schema_version"] == 36
    assert checkpoint.schema_version == document["schema_version"] == 6
    # Captured from this synthetic fixture after the schema 36 removal of the undo
    # snapshot `plugins` member, which is part of the hashed history payload (the 35
    # values were a79cc27c... and 543d9884...). Version tags are not hashed.
    assert checkpoint.before_history_hash == (
        "02504a3363e26ad29cb0007cc8344a802a34b9eaa5626554db4950c9ce8ef9fd"
    )
    assert checkpoint.after_history_hash == (
        "5813e6414a6719b8578a2efa6bc524787d8c0b3621dd0f4c0b6d1254f8f11981"
    )
    assert document["before_history_hash"] == checkpoint.before_history_hash
    assert document["after_history_hash"] == checkpoint.after_history_hash


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5, 7])
def test_checkpoint_schema_rejection_precedes_unimplemented_history_codec(version: int) -> None:
    sample = publication_case("old-checkpoint", compacted=True)
    checkpoint = sample.initial.checkpoint
    assert checkpoint is not None and checkpoint.schema_version == 6
    state = sample.initial.candidate
    initial = RestoreInput(
        state.history,
        state.story_summary,
        replace(checkpoint, schema_version=version),
        state.compaction_stack[-1],
        None,
    )
    unchanged = deepcopy(initial)
    with pytest.raises(ValueError, match="Unsupported compaction checkpoint schema"):
        restoring.run(initial)
    assert initial == unchanged


def test_undo_missing_or_superseded_checkpoint_fails_before_domain_policy() -> None:
    sample = publication_case("binding", compacted=True, recordless=True)
    with pytest.raises(ValueError, match="requires its owned"):
        undoing.run(UndoInput(sample.initial.candidate, None))
    sample.initial.candidate.compaction_stack.append(
        CompactionEntry("newer", "c000001", "manual", "later", 3, 3, 5)
    )
    with pytest.raises(ValueError, match="Restore newer"):
        undoing.run(UndoInput(sample.initial.candidate, sample.initial.checkpoint))


@pytest.mark.parametrize("fault", ["negative-floor", "gap", "duplicate", "keep-zero"])
def test_invalid_timeline_or_window_does_not_materialize(
    fault: Literal["negative-floor", "gap", "duplicate", "keep-zero"],
) -> None:
    history = publication_case("bad", compacted=False).initial.candidate.history
    keep = 1
    if fault == "negative-floor":
        history.compacted_through = -1
    elif fault == "gap":
        history.inputs[-1].turn_number = 4
    elif fault == "duplicate":
        history.inputs[-1].turn_number = 2
    else:
        keep = 0
    with pytest.raises(ValueError):
        partitioning.run(PartitionInput(history, keep))
