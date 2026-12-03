"""Real snapshot and undo.prepare runs; runner474–507 plus schema33 watcher correction.

The parent prepare test replaces only record collection with a finite fixture.
No original imports, serialization, I/O, full-turn or Undo API execution.
"""

from copy import deepcopy
from typing import Self

import pytest
from session_state_fakes import case
from test_turn_input_connections import Observer
from test_turn_preparation_connections import StatefulFilter

from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.extensions import PluginDocuments
from backend_logic.sessions.state.history import (
    HistoryRecord,
    InputRecord,
    PresenceEdit,
    WatcherState,
)
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.input.contracts import InputTexts, Submission
from backend_logic.sessions.turn.input.records.pipeline import Pipe as RecordPipe
from backend_logic.sessions.turn.input.snapshot import run as snapshotting
from backend_logic.sessions.turn.input.snapshot.pipeline import Pipe
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.sessions.undo.prepare import run as undoing
from backend_logic.sessions.undo.prepare.contracts import Input as UndoInput
from backend_logic.sessions.undo.prepare.contracts import UndoDraft
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.characters.disposition import Disposition, Dispositions
from backend_logic.world.characters.perspective import PersonView, Perspective
from backend_logic.world.direction.contracts import Act, Direction
from backend_logic.world.fronts.contracts import FrontState, NarrativeFront, PendingDecision
from backend_logic.world.physical.contracts import DurableState, ObjectEntity, PhysicalValue
from backend_logic.world.scene.audience.contracts import Audience
from backend_logic.world.scene.contracts import Scene


def current_state() -> SessionState:
    """Finite current state intentionally different from its previous input's anchor."""
    state = case("snapshot", 12, "private memory").state
    actor, other = ActorId("C1"), ActorId("C2")
    state.characters[actor].body.outfit = "blue coat"
    state.characters[actor].mind.current_mood = "curious"
    state.characters[other] = Character(
        Mind("Bia", "careful", ["another secret"], "hopeful"), Body("Bia", "sailor", "uniform")
    )
    state.scene = Scene(
        "New harbor",
        "dawn",
        [actor, other, "Player"],
        {"bell": "silent"},
        {"dock": ["pier"]},
        {actor: "dock", other: "dock"},
    )
    state.plugin_state = PluginDocuments({"fixture": {"notes": ["current"]}})
    state.character_perspectives = {
        actor: Perspective(1, 1, {other: PersonView("Bia", "sailor", 1)}, ["memory"], "old", 1)
    }
    state.dispositions = Dispositions({actor: {other: {"trust": Disposition(0.2, 0.3, 0.1)}}})
    state.direction = Direction("Arrival", [Act("a1", "Wait", "Ship arrives", 3, "Bell")], 0, 5)
    state.durable_state = DurableState(
        {
            "bell": ObjectEntity(
                "bell",
                "bell",
                "harbor",
                1,
                "u1",
                {"integrity": PhysicalValue("intact", 1, "u1", None)},
            )
        }
    )
    state.front_state = FrontState(
        2,
        [NarrativeFront("dock", "Dock", "Waiting", [actor], "active", ["bell"], [])],
        [],
        [PendingDecision("d1", "dock", actor, "Wait?", ["bell"], "pending", None, "")],
        "dock",
    )
    state.presence_edit_stack = [
        PresenceEdit(
            "edit1",
            "earlier",
            "human",
            [actor, "Player"],
            [actor, other, "Player"],
            11,
            deepcopy(state.front_state),
            deepcopy(state.front_state),
        )
    ]
    state.watcher = WatcherState(4, 6, True)
    state.narrative_tick = 7
    state.turns_since_injected_event = 3
    return state


@pytest.mark.parametrize("has_direction", [False, True])
def test_real_snapshot_captures_every_current_field_without_aliases(has_direction: bool) -> None:
    state = current_state()
    if not has_direction:
        state.direction = None
    unchanged = deepcopy(state)
    actor, other = ActorId("C1"), ActorId("C2")
    snapshot = snapshotting.run(state)
    second = snapshotting.run(state)
    expected = deepcopy(snapshot)

    assert snapshot.scene == state.scene
    assert snapshot.turns_since_injected_event == 3
    assert snapshot.bodies == {
        actor: Body("Ada", "traveler", "blue coat"),
        other: Body("Bia", "sailor", "uniform"),
    }
    assert snapshot.moods == {actor: "curious", other: "hopeful"}
    assert snapshot.plugins == state.plugin_state
    assert snapshot.perspectives == state.character_perspectives
    assert snapshot.dispositions == state.dispositions
    assert snapshot.narrative_tick == 7
    assert type(snapshot.narrative_tick) is int
    assert type(snapshot.turns_since_injected_event) is int
    assert snapshot.direction == state.direction
    assert snapshot.durable_state == state.durable_state
    assert snapshot.front_state == state.front_state
    assert snapshot.presence_edits == state.presence_edit_stack
    assert snapshot.watcher == WatcherState(4, 6, True)
    assert snapshot != state.history.inputs[-1].before
    assert state == unchanged
    assert second == expected and second is not snapshot

    # Mutate nested values rather than merely replacing top-level references.
    snapshot.scene.present_characters.clear()
    snapshot.scene.physical_facts["bell"] = "ringing"
    snapshot.scene.zones["dock"].append("new")
    snapshot.scene.positions[actor] = "pier"
    snapshot.bodies[actor].name = "changed"
    snapshot.bodies[actor].physical_description = "changed"
    snapshot.bodies[actor].outfit = "changed"
    snapshot.bodies.pop(other)
    snapshot.moods[other] = "changed"
    plugin = snapshot.plugins.by_plugin["fixture"]
    assert isinstance(plugin, dict)
    notes = plugin["notes"]
    assert isinstance(notes, list)
    notes.append("changed")
    snapshot.perspectives[actor].people[other].reference = "changed"
    snapshot.perspectives[actor].recent_memory.append("changed")
    snapshot.dispositions.per_dyad[actor][other]["trust"].value = 0.8
    if has_direction:
        assert snapshot.direction is not None
        snapshot.direction.acts[0].summary = "changed"
    else:
        assert snapshot.direction is None
    bell = snapshot.durable_state.physical_entities["bell"]
    assert isinstance(bell, ObjectEntity)
    bell.dimensions["integrity"].state = "damaged"
    snapshot.front_state.fronts[0].participants.clear()
    snapshot.front_state.decisions[0].depends_on.append("changed")
    snapshot.presence_edits[0].before.clear()
    snapshot.presence_edits[0].after.clear()
    snapshot.presence_edits[0].front_state_before.fronts[0].participants.clear()
    snapshot.presence_edits[0].front_state_after.decisions[0].depends_on.clear()
    snapshot.watcher.quiet_turns = 99
    snapshot.watcher.last_intervention_tick = 99
    snapshot.watcher.silence_spent = False
    assert state == unchanged and second == expected

    state.characters[actor].body.outfit = "later"
    state.characters[actor].mind.current_mood = "later"
    state.plugin_state.by_plugin.clear()
    state.character_perspectives[actor].recent_memory.clear()
    state.watcher.quiet_turns = 100
    assert second == expected


@pytest.mark.parametrize("recordless", [False, True])
def test_snapshot_and_real_undo_prepare_restore_current_not_previous_anchor(
    recordless: bool,
) -> None:
    state = current_state()
    actor = ActorId("C1")
    before = deepcopy(state)
    anchor = snapshotting.run(state)
    rows = [] if recordless else [HistoryRecord(actor, "Hello", "speech", False, None, "zone")]
    state.history.inputs.append(InputRecord(2, anchor, None, rows))
    state.characters[actor].body.outfit = "wet coat"
    state.characters[actor].mind.current_mood = "worried"
    state.scene.location = "Outside"
    state.plugin_state.by_plugin.clear()
    state.character_perspectives.clear()
    state.dispositions.per_dyad.clear()
    state.direction = None
    state.durable_state.physical_entities.clear()
    state.front_state.fronts.clear()
    state.presence_edit_stack.clear()
    state.watcher = WatcherState(0, 8, False)
    state.narrative_tick = 8
    state.turns_since_injected_event = 4
    changed = deepcopy(state)

    result = undoing.run(UndoInput(state, None))
    assert isinstance(result, UndoDraft)
    assert result.candidate == before
    assert (result.removed_turn_number, result.removed_records) == (2, 0 if recordless else 1)
    assert result.candidate.history.inputs[-1].before != anchor
    assert result.candidate.revision == 12
    assert state == changed
    result.candidate.watcher.quiet_turns = 99
    result.candidate.characters[actor].body.outfit = "detached"
    assert anchor.watcher == WatcherState(4, 6, True)
    assert anchor.bodies[actor].outfit == "blue coat"
    assert state == changed


async def test_parent_prepare_captures_post_filter_current_state_with_real_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = current_state()
    unchanged = deepcopy(state)
    sequence: list[str] = []
    locks = LockRegistry()
    observer = Observer(sequence)
    transform = StatefulFilter(sequence, locks)
    checked = checking.run(Submission(InputTexts("hello", "", "", ""), None, False, None, None))

    def scope(pipe: RecordPipe) -> RecordPipe:
        assert pipe.container.input is not None
        assert pipe.container.input.state.plugin_state == PluginDocuments(
            {"fixture": {"note": "translation cache"}}
        )
        pipe.container.audience = Audience(None, "zone")
        return pipe

    def collect(pipe: RecordPipe) -> RecordPipe:
        assert pipe.container.input is not None
        assert pipe.container.audience == Audience(None, "zone")
        assert pipe.container.input.move.texts.speech == "HELLO"
        pipe.container.records = [
            HistoryRecord(ActorId("C1"), "HELLO", "speech", True, None, "zone")
        ]
        return pipe

    monkeypatch.setattr(RecordPipe, "scope_audience", scope)
    monkeypatch.setattr(RecordPipe, "collect", collect)
    async with locks.session(state.session_id):
        frame = await preparing.run(
            PrepareInput(state, checked),
            input_filter=transform,
            observer=observer,
            new_operation_id=lambda: "snapshot-op",
        )
    assert frame.anchor.plugins == PluginDocuments({"fixture": {"note": "translation cache"}})
    assert frame.anchor.plugins == frame.before.plugin_state
    assert frame.anchor.scene == state.scene
    assert frame.anchor.narrative_tick == 7
    assert frame.anchor.watcher == WatcherState(4, 6, True)
    assert frame.anchor != state.history.inputs[-1].before
    assert frame.before.history == state.history
    assert frame.turn_number == 2 and frame.base_revision == 12
    assert frame.records == [HistoryRecord(ActorId("C1"), "HELLO", "speech", True, None, "zone")]
    assert sequence == ["raw", "filter", "effective"]
    assert state == unchanged
    frame.before.plugin_state.by_plugin.clear()
    frame.before.watcher.quiet_turns = 99
    assert frame.anchor.plugins == PluginDocuments({"fixture": {"note": "translation cache"}})
    assert frame.anchor.watcher == WatcherState(4, 6, True)
    assert state == unchanged


class UncopyableWatcher(WatcherState):
    def __deepcopy__(self, memo: dict[int, object]) -> Self:
        raise ValueError("synthetic late copy failure")


def test_capture_requires_input_and_publishes_only_a_complete_snapshot() -> None:
    empty = Pipe()
    with pytest.raises(RuntimeError, match="requires current state"):
        empty.capture()
    assert empty.container.snapshot is None
    with pytest.raises(RuntimeError, match="has not completed"):
        empty.materialize()

    state = current_state()
    pipe = Pipe.get(state)
    state.watcher = UncopyableWatcher(4, 6, True)
    with pytest.raises(ValueError, match="late copy failure"):
        pipe.capture()
    assert pipe.container.snapshot is None
    with pytest.raises(RuntimeError, match="has not completed"):
        pipe.materialize()

    state.watcher = WatcherState(4, 6, True)
    assert pipe.capture() is pipe
    completed = pipe.materialize()
    unchanged = deepcopy(completed)
    state.watcher = UncopyableWatcher(8, 9, False)
    with pytest.raises(ValueError, match="late copy failure"):
        pipe.capture()
    assert pipe.container.snapshot is completed and completed == unchanged
