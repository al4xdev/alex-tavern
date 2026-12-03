"""Real preparation/draft handoffs with finite snapshot and record leaves."""

import asyncio
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

import pytest
from session_state_fakes import case, install_decoder
from test_input_history_connections import install_history_encoder
from test_turn_input_connections import Filter, Observer
from turn_publication_fakes import publication_case

from backend_logic.conversation.contracts import BoundaryError
from backend_logic.sessions.compaction.contracts import CompactedState
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.history import (
    CompactionEntry,
    HistoryRecord,
    InputHistory,
    UndoSnapshot,
)
from backend_logic.sessions.state.load import run as loading
from backend_logic.sessions.turn.acceptance import run as accepting
from backend_logic.sessions.turn.acceptance.contracts import Input as AcceptanceInput
from backend_logic.sessions.turn.acceptance.contracts import NeedsFinalization, NoInputAccepted
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.input.contracts import (
    InputContext,
    InputTexts,
    ResolvedInput,
    Routing,
    Submission,
)
from backend_logic.sessions.turn.input.records.contracts import Input as RecordInput
from backend_logic.sessions.turn.input.records.pipeline import Pipe as RecordPipe
from backend_logic.sessions.turn.input.snapshot.pipeline import Pipe as SnapshotPipe
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input, PreparedInput
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.scene.audience.contracts import Audience


@dataclass
class StatefulFilter(Filter):
    corrupt_envelope: bool = False

    async def filter(self, initial: InputTexts, *, context: InputContext) -> InputTexts:
        result = await super().filter(initial, context=context)
        context.state.plugin_state.by_plugin["fixture"] = {"note": "translation cache"}
        if self.corrupt_envelope:
            context.state.revision += 1
        return result


def install_leaves(
    monkeypatch: pytest.MonkeyPatch,
    before: SessionState,
    anchor: UndoSnapshot,
    move: ResolvedInput,
    records: list[HistoryRecord],
    sequence: list[str],
) -> None:
    def capture(pipe: SnapshotPipe) -> SnapshotPipe:
        assert pipe.container.input == before
        sequence.append("anchor")
        pipe.container.snapshot = deepcopy(anchor)
        return pipe

    def audience(pipe: RecordPipe) -> RecordPipe:
        assert pipe.container.input == RecordInput(before, move)
        sequence.append("scope")
        pipe.container.audience = Audience(None, "zone")
        return pipe

    def collect(pipe: RecordPipe) -> RecordPipe:
        assert pipe.container.input == RecordInput(before, move)
        assert pipe.container.audience == Audience(None, "zone")
        sequence.append("records")
        pipe.container.records = deepcopy(records)
        return pipe

    monkeypatch.setattr(SnapshotPipe, "capture", capture)
    monkeypatch.setattr(RecordPipe, "scope_audience", audience)
    monkeypatch.setattr(RecordPipe, "collect", collect)


@pytest.mark.parametrize("finite_leaves", [True, False])
async def test_load_prepare_probe_and_draft_share_one_caller_lock_and_precompaction_anchor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    finite_leaves: bool,
) -> None:
    fixture = case("frame", 7, "private")
    store, locks = FileStore(tmp_path), LockRegistry()
    store.write_json("sessions/frame/state.json", fixture.document)
    install_decoder(monkeypatch, (fixture,), locks, asyncio.Event())
    sequence: list[str] = []
    observer = Observer(sequence)
    transform = StatefulFilter(sequence, locks)
    submission = Submission(InputTexts("hello", "secret", " ", "wind"), None, False, None, None)
    checked = checking.run(submission)
    before = deepcopy(fixture.state)
    before.plugin_state.by_plugin["fixture"] = {"note": "translation cache"}
    anchor = deepcopy(before.history.inputs[0].before)
    anchor.narrative_tick = 1
    anchor.turns_since_injected_event = 1
    anchor.perspectives = deepcopy(before.character_perspectives)
    anchor.plugins = deepcopy(before.plugin_state)
    move = ResolvedInput(
        InputTexts("HELLO", "secret", " ", "WIND"),
        Routing(None, False, None),
        None,
        None,
        ("speech",),
    )
    records = [
        HistoryRecord(ActorId("C1"), "HELLO", "speech", True, None, "zone"),
        HistoryRecord(ActorId("C1"), "secret", "thought", False, None, "zone"),
        HistoryRecord(ActorId("C1"), " ", "action", False, None, "zone"),
    ]
    if finite_leaves:
        install_leaves(monkeypatch, before, anchor, move, records, sequence)
    async with locks.session("frame"):
        loaded = loading.run(fixture.state.session_id, store=store)
        assert loaded.state is not None
        frame = await preparing.run(
            Input(loaded.state, checked),
            input_filter=transform,
            observer=observer,
            new_operation_id=lambda: "frame-op",
        )
        assert frame == PreparedInput(before, 7, 2, anchor, move, records)
        assert loaded.state == fixture.state
        probe = drafting.run(DraftInput(frame, None))
        assert probe.state.history.current_turn_number == 2
        assert probe.state.history.inputs[-1].before == anchor
        assert probe.state.history.inputs[-1].records == records
        assert probe.state.revision == 7 and probe.checkpoint is None
        probe.state.history.inputs[-1].before.scene.location = "probe mutation"
        probe.state.scene.location = "different"
        actual = drafting.run(DraftInput(frame, None))
        assert actual.state.scene.location == "Harbor"
        assert actual.anchor.scene.location == "Harbor"
        assert actual.state.history.inputs[-1].before.scene.location == "Harbor"
        assert frame.before == before and frame.anchor == anchor
    assert sequence == ["raw", "filter", "effective"] + (
        ["anchor", "scope", "records"] if finite_leaves else []
    )
    assert observer.raw[0].turn_number == observer.effective_entries[0].turn_number == 2
    assert transform.contexts[0].state is not loaded.state
    assert store.read_json("sessions/frame/state.json") == fixture.document


@pytest.mark.parametrize("failure", ["throw", "cancel", "envelope"])
async def test_failed_preparation_preserves_loaded_state_and_surviving_audit(
    failure: Literal["throw", "cancel", "envelope"],
) -> None:
    state = case("failure", 9, "private").state
    unchanged = deepcopy(state)
    sequence: list[str] = []
    locks = LockRegistry()
    transform = StatefulFilter(
        sequence,
        locks,
        mode="normal" if failure == "envelope" else failure,
        corrupt_envelope=failure == "envelope",
    )
    observer = Observer(sequence)
    checked = checking.run(Submission(InputTexts("hello", "", "", ""), None, False, None, None))
    async with locks.session("failure"):
        with pytest.raises(
            asyncio.CancelledError
            if failure == "cancel"
            else ValueError
            if failure == "envelope"
            else BoundaryError
        ):
            await preparing.run(
                Input(state, checked),
                input_filter=transform,
                observer=observer,
                new_operation_id=lambda: "failure-op",
            )
    assert state == unchanged and len(observer.raw) == 1
    assert len(observer.effective_entries) == (1 if failure == "envelope" else 0)


@pytest.mark.parametrize("recordless", [False, True])
def test_probe_and_compacted_draft_preserve_frame_before_image_and_step(
    monkeypatch: pytest.MonkeyPatch,
    recordless: bool,
) -> None:
    sample = publication_case("compact-frame", compacted=True, recordless=recordless)
    install_history_encoder(monkeypatch, sample)
    checkpoint = sample.initial.checkpoint
    assert checkpoint is not None
    before = deepcopy(sample.initial.candidate)
    before.history = deepcopy(checkpoint.before_history)
    before.story_summary = checkpoint.before_story_summary
    before.compaction_stack.clear()
    before.revision = 3
    before.narrative_tick = 2
    before.turns_since_injected_event = 0
    before.character_perspectives = {}
    move = ResolvedInput(
        InputTexts("", "", "" if recordless else "look", "wind"),
        Routing(None, recordless, None),
        None,
        None,
        (),
    )
    rows = (
        [] if recordless else [HistoryRecord(ActorId("C1"), "look", "action", False, None, "zone")]
    )
    frame = PreparedInput(before, 3, 3, deepcopy(sample.initial.anchor), move, rows)
    compacted = CompactedState(
        InputHistory(1, deepcopy(sample.initial.candidate.history.inputs[:1])),
        sample.initial.candidate.story_summary,
        deepcopy(before.plugin_state),
        sample.initial.candidate.compaction_stack[-1],
        checkpoint,
    )
    unchanged = deepcopy(frame)
    probe = drafting.run(DraftInput(frame, None))
    result = drafting.run(DraftInput(frame, compacted))
    assert (
        probe.state.history.compacted_through == 0 and result.state.history.compacted_through == 1
    )
    assert probe.turn_number == result.turn_number == 3
    assert probe.state.revision == result.state.revision == 3
    assert result.state.history.inputs[-1].records == frame.records
    assert (
        result.state.history.inputs[-1].automatic_compaction_checkpoint_id
        == checkpoint.checkpoint_id
    )
    assert result.anchor == frame.anchor
    selection = accepting.run(AcceptanceInput(result, 0))
    assert selection == (NoInputAccepted() if recordless else NeedsFinalization(False))
    assert accepting.run(AcceptanceInput(result, 1)) == NeedsFinalization(True)
    assert frame == unchanged  # Discarding both drafts leaves the original uncompacted frame.
    assert result.checkpoint is not None
    result.checkpoint.before_history.inputs.clear()
    assert checkpoint.before_history.inputs
    with pytest.raises(ValueError, match="checksum"):
        drafting.run(DraftInput(frame, replace(compacted, story_summary="changed")))
    with pytest.raises(ValueError, match="revision or step"):
        drafting.run(DraftInput(replace(frame, turn_number=4), None))


def test_pending_recordless_group_does_not_reset_clock_or_imply_publication() -> None:
    state = case("empty-floor", 11, "private").state
    anchor = deepcopy(state.history.inputs[0].before)
    anchor.narrative_tick = 1
    anchor.turns_since_injected_event = 1
    anchor.perspectives = deepcopy(state.character_perspectives)
    state.history = InputHistory(2, [])
    state.compaction_stack = [CompactionEntry("manual", None, "manual", "earlier", 3, 3, 10)]
    move = ResolvedInput(InputTexts("", "", "", ""), Routing(None, True, None), None, None, ())
    frame = PreparedInput(state, 11, 3, anchor, move, [])
    result = drafting.run(DraftInput(frame, None))
    assert result.state.history.current_turn_number == 3
    assert result.state.history.inputs[-1].records == []
    assert state.history == InputHistory(2, []) and result.state.revision == 11
