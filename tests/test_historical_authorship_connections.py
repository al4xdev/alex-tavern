"""Real record/frame/inverse runs, not public projection or setup/fork transactions.

Source runner3866 + reader_state122–129 motivates the explicit schema34 divergence.
Setup/commit below are labeled fixture transitions; no original runtime is imported.
"""

import hashlib
import json
from copy import deepcopy

import pytest
from session_state_fakes import case
from test_input_history_connections import install_history_encoder
from test_turn_input_connections import Filter, Observer
from turn_publication_fakes import publication_case

from backend_logic.sessions.compaction.checkpoint.admit import run as admitting
from backend_logic.sessions.compaction.checkpoint.admit.contracts import Input as AdmitInput
from backend_logic.sessions.compaction.history.restore import run as restoring
from backend_logic.sessions.compaction.history.restore.contracts import Input as RestoreInput
from backend_logic.sessions.state.contracts import ControlOwnership
from backend_logic.sessions.state.history_encode import run as encoding
from backend_logic.sessions.state.history_encode.contracts import HistoryImage
from backend_logic.sessions.state.history_encode.pipeline import Pipe as HistoryPipe
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.input.contracts import (
    InputTexts,
    ResolvedInput,
    Routing,
    Submission,
)
from backend_logic.sessions.turn.input.records import run as recording
from backend_logic.sessions.turn.input.records.contracts import Input as RecordsInput
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.sessions.undo.prepare import run as undoing
from backend_logic.sessions.undo.prepare.contracts import Input as UndoInput
from backend_logic.sessions.undo.prepare.contracts import UndoDraft
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId


async def test_two_actor_inputs_keep_authors_after_control_switch_and_real_undo() -> None:
    state = case("historical-author", 5, "older C1 thought").state
    a, b, recipient = ActorId("C1"), ActorId("C2"), ActorId("C3")
    for actor, name in ((b, "Bia"), (recipient, "Clara")):
        state.characters[actor] = deepcopy(state.characters[a])
        state.characters[actor].mind.name = name
        state.characters[actor].body.name = name
    state.scene.present_characters = [a, b, recipient, "Player"]
    unchanged = deepcopy(state)
    locks = LockRegistry()
    sequence: list[str] = []
    observer, transform = Observer(sequence), Filter(sequence, locks)
    checked = checking.run(
        Submission(
            InputTexts("whisper to C3", "C1 private thought", "", ""),
            None,
            False,
            ("C3",),
            None,
        )
    )
    async with locks.session(state.session_id):
        first = await preparing.run(
            PrepareInput(state, checked),
            input_filter=transform,
            observer=observer,
            new_operation_id=lambda: "first",
        )
        first_draft = drafting.run(DraftInput(first, None))
        first_rows = deepcopy(first_draft.state.history.inputs[-1].records)
        assert [row.speaker for row in first_rows] == [a, a]
        assert first_rows[0].audience == [recipient] and first_rows[0].audience_origin == "whisper"
        assert first_rows[1].audience is None and first_rows[1].content_type == "thought"
        assert state == unchanged

        # Fixture transition representing text commit + subsequent setup edit.
        # The missing public owners are NOT executed/proved by these assignments.
        switched = deepcopy(first_draft.state)
        switched.revision += 2
        switched.control = ControlOwnership(b)
        next_checked = checking.run(
            Submission(
                InputTexts("", "C2 different thought", "", ""),
                None,
                False,
                None,
                None,
            )
        )
        second = await preparing.run(
            PrepareInput(switched, next_checked),
            input_filter=transform,
            observer=observer,
            new_operation_id=lambda: "second",
        )
        second_draft = drafting.run(DraftInput(second, None))
        assert second_draft.state.history.inputs[-2].records == first_rows
        assert second_draft.state.history.inputs[-1].records[0].speaker == b
        later = deepcopy(second_draft.state)
        later.revision += 2  # Fixture transition: text commit + later identity edit.
        later.characters[a].body.name = "Later identity edit"
        undone = undoing.run(UndoInput(later, None))
        assert isinstance(undone, UndoDraft)
        assert undone.candidate.control.controlled_character_id == b
        assert undone.candidate.history.inputs[-1].records == first_rows
        assert undone.candidate.characters[a].body.name == "Later identity edit"
        assert undone.candidate.history.current_turn_number == 2
        assert undone.candidate.revision == 9  # Public undo must advance it separately.
        # A copy preserves identity too; this is NOT the still-missing fork operation.
        copied_history = deepcopy(undone.candidate.history)
        assert copied_history.inputs[-1].records == first_rows
    assert [entry.turn_number for entry in observer.raw] == [2, 3]
    assert b not in (first_rows[0].audience or [])
    assert all(row.speaker != b for row in first_rows)
    # Public privacy still requires actual reader/model projection, not this metadata assertion.


def test_actual_checkpoint_restore_and_undo_preserve_authors_and_later_control(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = publication_case("authors-checkpoint", compacted=True)
    install_history_encoder(monkeypatch, sample)
    checkpoint = sample.initial.checkpoint
    assert checkpoint is not None
    state = sample.initial.candidate
    a, b = ActorId("C1"), ActorId("C2")
    state.characters[b] = deepcopy(state.characters[a])
    state.control = ControlOwnership(b)  # Setup fixture transition, not a setup API.
    state.scene.present_characters = [a, b, "Player"]
    state.revision += 1
    entry = state.compaction_stack[-1]
    before = deepcopy(state)
    restored = restoring.run(
        RestoreInput(state.history, state.story_summary, checkpoint, entry, None)
    )
    assert [group.turn_number for group in restored.history.inputs] == [1, 2, 3]
    assert restored.history.inputs[0].records[0].speaker == a
    assert restored.history.inputs[-1].records[0].speaker == a
    assert restored.history.inputs[-1].records[-1].speaker == "Narrator"
    undone = undoing.run(UndoInput(state, checkpoint))
    assert isinstance(undone, UndoDraft)
    assert undone.candidate.control.controlled_character_id == b
    # C2 was introduced AFTER this anchor. Domain restore keeps the older scene
    # while preserving control metadata: this draft is NOT canonically admissible.
    # The missing public inverse owner must resolve/reject that conflict before save.
    assert b not in undone.candidate.scene.present_characters
    assert all(
        row.speaker == a for group in undone.candidate.history.inputs for row in group.records
    )
    assert state == before
    assert checkpoint.before_history.inputs[0].records[0].speaker == a


def test_author_is_in_actual_checkpoint_hash_not_rederived_from_control(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = publication_case("author-hash", compacted=True)
    checkpoint, document = sample.initial.checkpoint, sample.checkpoint_document
    assert checkpoint is not None and document is not None
    changed = deepcopy(checkpoint)
    changed.before_history.inputs[0].records[0].speaker = ActorId("C2")
    wire = deepcopy(document["before_history"])
    assert isinstance(wire, dict) and isinstance(wire["inputs"], list)
    group = wire["inputs"][0]
    assert isinstance(group, dict) and isinstance(group["records"], list)
    row = group["records"][0]
    assert isinstance(row, dict)
    row["speaker"] = "C2"
    image = json.dumps(wire, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(image).hexdigest() != checkpoint.before_history_hash

    def encode_changed(pipe: HistoryPipe) -> HistoryPipe:
        assert pipe.container.input == changed.before_history
        pipe.container.output = HistoryImage(image)
        return pipe

    monkeypatch.setattr(HistoryPipe, "encode_current_timeline", encode_changed)
    with pytest.raises(ValueError, match="history checksum"):
        admitting.run(AdmitInput(changed, sample.initial.candidate.compaction_stack[-1], None))


def test_nominal_actor_wrapper_cannot_restore_ambiguous_player_history() -> None:
    state = case("invalid-author", 5, "private").state
    state.history.inputs[0].records[0].speaker = ActorId("Player")
    with pytest.raises(ValueError, match="stable historical author"):
        encoding.run(state.history)  # Real guard BEFORE the remaining codec NIE.


@pytest.mark.parametrize("author", ["Player", "Narrator", "missing"])
def test_input_requires_known_nonreserved_author(author: str) -> None:
    state = case("invalid-input-author", 5, "private").state
    if author != "missing":
        state.characters[ActorId(author)] = deepcopy(state.characters[ActorId("C1")])
    state.control = ControlOwnership(ActorId(author))
    move = ResolvedInput(
        InputTexts("speech", "", "", ""), Routing(None, False, None), None, None, ()
    )
    with pytest.raises(ValueError, match="Audience requires a registered nonreserved author"):
        recording.run(RecordsInput(state, move))
