"""Real undo preparation: runner3225–3249 plus the schema33 watcher correction.

Only automatic-checkpoint history encoding uses the existing finite wire fake.
No domain policy, input selection or history restoration is replaced.
"""

from copy import deepcopy
from dataclasses import replace
from typing import Literal

import pytest
from session_state_fakes import case
from test_input_history_connections import install_history_encoder
from turn_publication_fakes import publication_case

from backend_logic.catalog.presets.contracts import PresetName
from backend_logic.sessions.state.contracts import ControlOwnership
from backend_logic.sessions.state.extensions import PluginDocuments
from backend_logic.sessions.state.history import (
    CompactionEntry,
    InputHistory,
    PresenceEdit,
    WatcherState,
)
from backend_logic.sessions.undo.prepare import run as undoing
from backend_logic.sessions.undo.prepare.contracts import Input, NoUndo, UndoDraft
from backend_logic.sessions.undo.prepare.pipeline import Pipe
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.characters.disposition import Disposition, Dispositions
from backend_logic.world.characters.perspective import PersonView, Perspective
from backend_logic.world.direction.contracts import Act, Direction
from backend_logic.world.fronts.contracts import FrontState, NarrativeFront, PendingDecision
from backend_logic.world.physical.contracts import DurableState, ObjectEntity, PhysicalValue
from backend_logic.world.scene.contracts import Scene


@pytest.mark.parametrize("recordless", [False, True])
@pytest.mark.parametrize("has_direction", [False, True])
def test_complete_snapshot_preserves_later_identity_and_detaches_every_domain(
    recordless: bool, has_direction: bool
) -> None:
    state = case("whole-domain", 17, "private thought").state
    actor, absent, added = ActorId("C1"), ActorId("C2"), ActorId("C3")
    owned = state.history.inputs[-1]
    if recordless:
        owned.records.clear()
    before = owned.before
    before.scene = Scene(
        "Old harbor",
        "dawn",
        [actor, "Player"],
        {"bell": "silent"},
        {"dock": ["pier"]},
        {actor: "dock"},
    )
    before.bodies[absent] = Body("Removed actor", "sailor", "uniform")
    before.moods[absent] = "hopeful"
    before.plugins = PluginDocuments({"fixture": {"notes": ["before"]}})
    before.perspectives = {
        actor: Perspective(0, 0, {absent: PersonView("Bia", "sailor", 0)}, ["memory"], "old", 0)
    }
    before.dispositions = Dispositions({actor: {absent: {"trust": Disposition(0.2, 0.3, 0.1)}}})
    before.durable_state = DurableState(
        {
            "bell": ObjectEntity(
                "bell",
                "bell",
                "harbor",
                0,
                "u0",
                {"integrity": PhysicalValue("intact", 0, "u0", None)},
            )
        }
    )
    before.front_state = FrontState(
        2,
        [NarrativeFront("dock", "Dock", "Waiting", [actor], "active", ["bell"], [])],
        [],
        [PendingDecision("d1", "dock", actor, "Wait?", ["bell"], "pending", None, "")],
        "dock",
    )
    before.presence_edits = [
        PresenceEdit(
            "edit1",
            "earlier",
            "human",
            [actor, absent, "Player"],
            [actor, "Player"],
            12,
            deepcopy(before.front_state),
            deepcopy(before.front_state),
        )
    ]
    before.direction = (
        Direction("Arrival", [Act("a1", "Wait", "Ship arrives", 3, "Bell rings")], 0, 0)
        if has_direction
        else None
    )
    before.watcher = WatcherState(4, 0, True)
    before.turns_since_injected_event = 3

    # Later identity/config edits are not owned by the snapshot. C2 was removed;
    # C3 was added after it and must not acquire another actor's historical fields.
    state.characters[actor] = Character(
        Mind("Ada renamed", "bold now", ["new private knowledge"], "worried"),
        Body("Later public name", "wet traveler", "new jacket"),
    )
    state.characters[added] = Character(Mind("Cy", "quiet", [], "alert"), Body("Cy", "tall", "hat"))
    state.control = ControlOwnership(added)
    state.character_preset_ids = {actor: PresetName("later-preset")}
    state.narrator_directives = "Later directives."
    state.scenario_source_id = "later-scenario"
    state.story_summary = "Keep this summary."
    state.direction = Direction("Later", [Act("a2", "Leave", "Gone", 8, "Rain")], 0, 1)
    state.watcher = WatcherState(0, 1, False)
    state.dispositions = Dispositions({})
    unchanged = deepcopy(state)
    snapshot_unchanged = deepcopy(before)
    expected = replace(
        deepcopy(state),
        characters={
            actor: Character(
                Mind("Ada renamed", "bold now", ["new private knowledge"], "calm"),
                Body("Later public name", "traveler", "coat"),
            ),
            added: deepcopy(state.characters[added]),
        },
        history=InputHistory(0, []),
        scene=deepcopy(before.scene),
        plugin_state=deepcopy(before.plugins),
        character_perspectives=deepcopy(before.perspectives),
        dispositions=deepcopy(before.dispositions),
        durable_state=deepcopy(before.durable_state),
        front_state=deepcopy(before.front_state),
        presence_edit_stack=deepcopy(before.presence_edits),
        direction=deepcopy(before.direction),
        watcher=WatcherState(4, 0, True),
        narrative_tick=0,
        turns_since_injected_event=3,
    )

    result = undoing.run(Input(state, None))
    assert isinstance(result, UndoDraft)
    restored = result.candidate
    assert restored == expected
    assert (result.removed_turn_number, result.removed_records) == (1, 0 if recordless else 1)
    assert absent not in restored.characters
    assert restored.revision == 17
    assert state == unchanged and before == snapshot_unchanged

    # Nested mutations catch shallow copies, not merely replacement of top-level maps.
    restored.scene.zones["dock"].append("new zone")
    restored.scene.physical_facts["bell"] = "ringing"
    restored.scene.positions[actor] = "pier"
    restored.scene.present_characters.clear()
    plugin = restored.plugin_state.by_plugin["fixture"]
    assert isinstance(plugin, dict)
    notes = plugin["notes"]
    assert isinstance(notes, list)
    notes.append("changed")
    restored.character_perspectives[actor].people[absent].reference = "changed"
    restored.character_perspectives[actor].recent_memory.append("changed")
    restored.dispositions.per_dyad[actor][absent]["trust"].value = 0.8
    bell = restored.durable_state.physical_entities["bell"]
    assert isinstance(bell, ObjectEntity)
    bell.dimensions["integrity"].state = "damaged"
    restored.front_state.fronts[0].participants.append(added)
    restored.front_state.decisions[0].depends_on.append("changed")
    restored.presence_edit_stack[0].before.clear()
    restored.presence_edit_stack[0].after.clear()
    restored.presence_edit_stack[0].front_state_before.fronts[0].participants.clear()
    restored.presence_edit_stack[0].front_state_after.decisions[0].depends_on.clear()
    if has_direction:
        assert restored.direction is not None
        restored.direction.acts[0].summary = "changed"
    restored.watcher.quiet_turns = 99
    restored.characters[actor].body.outfit = "changed"
    restored.characters[actor].mind.knowledge.append("changed")
    restored.characters[added].mind.knowledge.append("changed")
    assert state == unchanged and before == snapshot_unchanged

    # A fresh run is independent of both the first result and later source mutations.
    second = undoing.run(Input(state, None))
    assert isinstance(second, UndoDraft) and second.candidate == expected
    before.scene.zones["dock"].clear()
    before.perspectives[actor].recent_memory.clear()
    before.watcher.silence_spent = False
    state.characters[actor].mind.knowledge.clear()
    assert second.candidate == expected


@pytest.mark.parametrize("recordless", [False, True])
def test_automatic_checkpoint_and_real_domain_restore_compose(
    monkeypatch: pytest.MonkeyPatch, recordless: bool
) -> None:
    sample = publication_case("automatic-domain", compacted=True, recordless=recordless)
    install_history_encoder(monkeypatch, sample)
    checkpoint = sample.initial.checkpoint
    assert checkpoint is not None
    state = sample.initial.candidate
    actor = ActorId("C1")
    state.characters[actor].body.name = "Later identity edit"
    state.characters[actor].body.outfit = "new coat"
    state.characters[actor].body.physical_description = "soaked traveler"
    state.characters[actor].mind.current_mood = "anxious"
    state.watcher = WatcherState(7, 3, True)
    initial = Input(state, checkpoint)
    unchanged = deepcopy(initial)
    expected = replace(
        deepcopy(state),
        characters={
            actor: Character(
                Mind("Ada", "careful", ["unspoken café memory"], "calm"),
                Body("Later identity edit", "traveler", "coat"),
            )
        },
        history=deepcopy(checkpoint.before_history),
        story_summary="",
        compaction_stack=[],
        character_perspectives={},
        narrative_tick=2,
        turns_since_injected_event=0,
        watcher=WatcherState(0, -999, False),
    )
    result = undoing.run(initial)
    assert isinstance(result, UndoDraft)
    assert result.candidate == expected
    assert (result.removed_turn_number, result.removed_records) == (3, 0 if recordless else 2)
    assert initial == unchanged
    result.candidate.history.inputs[0].before.scene.location = "detached"
    plugin = result.candidate.plugin_state.by_plugin["fixture"]
    assert isinstance(plugin, dict)
    plugin["note"] = "detached"
    result.candidate.watcher.quiet_turns = 50
    assert initial == unchanged


def test_recordless_ordinary_undo_keeps_manual_boundary_summary_and_stack() -> None:
    state = publication_case("manual-domain", compacted=False, recordless=True).initial.candidate
    state.history = InputHistory(2, [state.history.inputs[-1]])
    state.story_summary = "Earlier inputs summarized."
    state.compaction_stack = [CompactionEntry("manual", None, "manual", "earlier", 3, 3, 4)]
    unchanged = deepcopy(state)
    result = undoing.run(Input(state, None))
    assert isinstance(result, UndoDraft)
    assert result.candidate == replace(
        deepcopy(state),
        history=InputHistory(2, []),
        narrative_tick=2,
        turns_since_injected_event=0,
        character_perspectives={},
    )
    assert (result.removed_turn_number, result.removed_records) == (3, 0)
    assert isinstance(undoing.run(Input(result.candidate, None)), NoUndo)
    result.candidate.compaction_stack.clear()
    assert state == unchanged


def test_body_and_mood_maps_restore_independently_for_existing_actors() -> None:
    state = case("independent-maps", 8, "private").state
    actor, other = ActorId("C1"), ActorId("C2")
    state.characters[other] = Character(
        Mind("Bia", "kind", [], "new mood"), Body("Bia", "new", "new")
    )
    before = state.history.inputs[-1].before
    before.moods = {other: "old mood"}
    state.characters[actor].body.outfit = "new outfit"
    state.characters[actor].mind.current_mood = "preserved mood"
    unchanged = deepcopy(state)
    result = undoing.run(Input(state, None))
    assert isinstance(result, UndoDraft)
    assert result.candidate.characters == {
        actor: Character(
            Mind("Ada", "careful", ["private"], "preserved mood"), Body("Ada", "traveler", "coat")
        ),
        other: Character(Mind("Bia", "kind", [], "old mood"), Body("Bia", "new", "new")),
    }
    assert state == unchanged


@pytest.mark.parametrize("missing", ["candidate", "owned", "checkpoint"])
def test_domain_preconditions_fail_without_marking_completion(
    missing: Literal["candidate", "owned", "checkpoint"],
) -> None:
    state = case("guard", 9, "private").state
    pipe = Pipe.get(Input(state, None)).select_input().confirm_checkpoint().restore_history()
    if missing == "candidate":
        pipe.container.candidate = None
    elif missing == "owned":
        pipe.container.owned = None
    else:
        pipe.container.checkpoint_confirmed = False
    unchanged = deepcopy(pipe.container)
    with pytest.raises(RuntimeError, match="requires an admitted input and candidate"):
        pipe.restore_domain()
    assert not pipe.container.domain_restored
    assert pipe.container == unchanged
