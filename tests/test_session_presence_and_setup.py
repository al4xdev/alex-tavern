"""Administrative presence edits, LIFO undo, and session setup (S24 spec 1..18)."""

from collections.abc import Callable
from copy import deepcopy
from pathlib import Path

import pytest
from test_compaction_manual import SID
from test_compaction_restore import Harness
from test_undo_turn import Passthrough

from backend_logic.catalog.presets.contracts import PresetName
from backend_logic.sessions.errors import PresenceRevisionConflictError, SessionNotFoundError
from backend_logic.sessions.presence.set import run as setting_presence
from backend_logic.sessions.presence.set.contracts import (
    Input as SetInput,
)
from backend_logic.sessions.presence.set.contracts import (
    PresenceChangeRecord,
)
from backend_logic.sessions.presence.undo import run as undoing_presence
from backend_logic.sessions.presence.undo.contracts import (
    Input as UndoInput,
)
from backend_logic.sessions.presence.undo.contracts import (
    NotRestored,
    PresenceUndoRecord,
    Restored,
)
from backend_logic.sessions.setup import run as updating_setup
from backend_logic.sessions.setup.contracts import (
    Input as SetupInput,
)
from backend_logic.sessions.setup.contracts import (
    Output as SetupOutput,
)
from backend_logic.sessions.setup.contracts import (
    SetupChangeRecord,
)
from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.fronts.contracts import (
    FrontBeat,
    FrontState,
    NarrativeFront,
    PendingDecision,
)
from backend_logic.world.fronts.presence.contracts import LEFT_THE_SCENE

C1, C2, C3 = ActorId("C1"), ActorId("C2"), ActorId("C3")
PRESET_ANA = PresetName("s24-ana")


class PresenceRecorder:
    def __init__(self) -> None:
        self.change_entries: list[PresenceChangeRecord] = []
        self.undo_entries: list[PresenceUndoRecord] = []
        self.setup_entries: list[SetupChangeRecord] = []

    def record_change(self, entry: PresenceChangeRecord) -> None:
        self.change_entries.append(entry)

    def record_undo(self, entry: PresenceUndoRecord) -> None:
        self.undo_entries.append(entry)

    def record_setup(self, entry: SetupChangeRecord) -> None:
        self.setup_entries.append(entry)


class ChangeLog:
    def __init__(self, recorder: PresenceRecorder) -> None:
        self.recorder = recorder

    def record(self, entry: PresenceChangeRecord) -> None:
        self.recorder.record_change(entry)


class UndoLog:
    def __init__(self, recorder: PresenceRecorder) -> None:
        self.recorder = recorder

    def record(self, entry: PresenceUndoRecord) -> None:
        self.recorder.record_undo(entry)


class SetupLog:
    def __init__(self, recorder: PresenceRecorder) -> None:
        self.recorder = recorder

    def record(self, entry: SetupChangeRecord) -> None:
        self.recorder.record_setup(entry)


class Presets:
    def __init__(self, available: frozenset[PresetName]) -> None:
        self.available = available

    async def exists(self, preset_name: PresetName) -> bool:
        return preset_name in self.available


def beat(identity: str) -> FrontBeat:
    return FrontBeat(identity, "goal", "exit", "active", [], 0, 6, [], [], "", [])


def seeded_s24(tmp_path: Path) -> tuple[Harness, PresenceRecorder, SessionState]:
    run = Harness(tmp_path)
    state = run.seed()
    state.history.inputs = state.history.inputs[:3]
    state.characters = {
        C1: Character(Mind("Ana", "calm", [], "neutral"), Body("Ana", "plain", "plain")),
        C2: Character(Mind("Bruno", "calm", [], "neutral"), Body("Bruno", "plain", "plain")),
        C3: Character(Mind("Cora", "calm", [], "neutral"), Body("Cora", "plain", "plain")),
    }
    state.scene.present_characters = [C1, C2, C3, "Player"]
    state.front_state = FrontState(
        4,
        [
            NarrativeFront("f1", "front one", "sit 1", [C1, C2], "active", [], [beat("b1")]),
            NarrativeFront("f2", "front two", "sit 2", [C3], "active", [], [beat("b2")]),
        ],
        [],
        [
            PendingDecision("d1", "f1", C2, "q1", [], "pending", None, ""),
            PendingDecision("d2", None, C3, "q2", [], "pending", None, ""),
        ],
        "f1",
    )
    run.write(state)
    return run, PresenceRecorder(), state


def id_generator() -> Callable[[], str]:
    counter = 0

    def next_id() -> str:
        nonlocal counter
        counter += 1
        return f"{counter:08x}"

    return next_id


async def test_set_presence_reconciles_fronts_and_empties_front(tmp_path: Path) -> None:
    run, rec, initial = seeded_s24(tmp_path)
    next_id = id_generator()
    out1 = await setting_presence.run(
        SetInput(SessionId(SID), ["C1", "C3", "Player"], 7),
        store=run.store,
        locks=run.locks,
        clock=lambda: "2026-11-14T00:00:00+00:00",
        new_edit_id=next_id,
        log=ChangeLog(rec),
    )
    assert (out1.changed, out1.present_characters, out1.revision) == (True, [C1, C3, "Player"], 8)
    saved = run.read()
    assert saved.revision == 8
    assert saved.front_state.revision == 5
    assert saved.front_state.fronts[0].participants == [C1]
    assert saved.front_state.fronts[0].status == "active"
    assert saved.front_state.decisions[0].status == "invalidated"
    assert saved.front_state.decisions[0].reason == LEFT_THE_SCENE
    assert saved.front_state.decisions[1].status == "pending"
    assert len(saved.presence_edit_stack) == 1
    assert saved.presence_edit_stack[0].front_state_before == initial.front_state
    assert saved.presence_edit_stack[0].front_state_after == saved.front_state
    assert rec.change_entries == [
        PresenceChangeRecord(SessionId(SID), "human", [C2], 8, out1.edit_id, 3)
    ]

    # Case 2: removing C3 empties f2 -> suspended front & beat, d2 invalidated.
    out2 = await setting_presence.run(
        SetInput(SessionId(SID), ["C1", "Player"], 8),
        store=run.store,
        locks=run.locks,
        clock=lambda: "2026-11-14T00:01:00+00:00",
        new_edit_id=next_id,
        log=ChangeLog(rec),
    )
    saved2 = run.read()
    assert saved2.front_state.fronts[1].status == "suspended"
    assert saved2.front_state.fronts[1].beats[0].status == "suspended"
    assert saved2.front_state.decisions[1].status == "invalidated"
    assert saved2.front_state.decisions[1].reason == LEFT_THE_SCENE
    assert out2.revision == 9


async def test_set_presence_noop_and_refusals(tmp_path: Path) -> None:
    run, rec, _ = seeded_s24(tmp_path)
    out = await setting_presence.run(
        SetInput(SessionId(SID), ["C1", "C2", "C3", "Player"], 7),
        store=run.store,
        locks=run.locks,
        clock=lambda: "2026-11-14T00:00:00+00:00",
        new_edit_id=lambda: "aaaaaaaa",
        log=ChangeLog(rec),
    )
    assert out.revision == 8
    saved = run.read()
    assert saved.front_state.revision == 4
    assert saved.presence_edit_stack[0].before == saved.presence_edit_stack[0].after
    assert rec.change_entries[-1].changed_ids == []

    before_bytes = run.store.path(f"sessions/{SID}/state.json").read_bytes()
    with pytest.raises(PresenceRevisionConflictError, match="modified concurrently"):
        await setting_presence.run(
            SetInput(SessionId(SID), ["C1", "Player"], 7),
            store=run.store,
            locks=run.locks,
            clock=lambda: "t",
            new_edit_id=lambda: "bbbbbbbb",
            log=ChangeLog(rec),
        )
    assert run.store.path(f"sessions/{SID}/state.json").read_bytes() == before_bytes

    for bad, match in [
        ([], "cannot be empty"),
        (["C1", "C2"], 'exactly one "Player" marker'),
        (["C2", "C1", "Player"], "canonical order"),
        (["C1", "C1", "Player"], "duplicate character IDs"),
        (["C2", "Player"], "controlled character must always be present"),
        (["C1", "C9", "Player"], "unknown character IDs"),
    ]:
        with pytest.raises(ValueError, match=match):
            await setting_presence.run(
                SetInput(SessionId(SID), bad, 8),
                store=run.store,
                locks=run.locks,
                clock=lambda: "t",
                new_edit_id=lambda: "cccccccc",
                log=ChangeLog(rec),
            )
    assert run.store.path(f"sessions/{SID}/state.json").read_bytes() == before_bytes

    with pytest.raises(SessionNotFoundError):
        await setting_presence.run(
            SetInput(SessionId("ghost"), ["C1", "Player"], 1),
            store=run.store,
            locks=run.locks,
            clock=lambda: "t",
            new_edit_id=lambda: "dddddddd",
            log=ChangeLog(rec),
        )


async def test_undo_presence_empty_diverged_and_lifo_chain(tmp_path: Path) -> None:
    run, rec, initial = seeded_s24(tmp_path)
    empty_out = await undoing_presence.run(
        UndoInput(SessionId(SID)),
        store=run.store,
        locks=run.locks,
        log=UndoLog(rec),
    )
    assert empty_out == NotRestored(False, "No presence edit found.", 0)
    assert rec.undo_entries[-1] == PresenceUndoRecord(
        SessionId(SID), False, "No presence edit found.", 3
    )

    # Chain two edits: FULL -> WITHOUT_C2 (rev 8) -> ONLY_C1 (rev 9)
    await setting_presence.run(
        SetInput(SessionId(SID), ["C1", "C3", "Player"], 7),
        store=run.store,
        locks=run.locks,
        clock=lambda: "t1",
        new_edit_id=lambda: "11111111",
        log=ChangeLog(rec),
    )
    await setting_presence.run(
        SetInput(SessionId(SID), ["C1", "Player"], 8),
        store=run.store,
        locks=run.locks,
        clock=lambda: "t2",
        new_edit_id=lambda: "22222222",
        log=ChangeLog(rec),
    )

    # Diverge persisted presence -> refused without write
    diverged = run.read()
    diverged.scene.present_characters = [C1, C2, C3, "Player"]
    run.write(diverged)
    div_out = await undoing_presence.run(
        UndoInput(SessionId(SID)), store=run.store, locks=run.locks, log=UndoLog(rec)
    )
    assert isinstance(div_out, NotRestored)
    assert "changed again since this edit" in div_out.reason
    assert div_out.remaining_undo_depth == 2

    # Restore presence and diverge front revision -> refused without write
    diverged.scene.present_characters = [C1, "Player"]
    diverged.front_state.revision += 1
    run.write(diverged)
    div_fronts = await undoing_presence.run(
        UndoInput(SessionId(SID)), store=run.store, locks=run.locks, log=UndoLog(rec)
    )
    assert isinstance(div_fronts, NotRestored) and div_fronts.remaining_undo_depth == 2

    # Fix front revision back -> LIFO undo restores WITHOUT_C2 then FULL
    diverged.front_state.revision -= 1
    run.write(diverged)
    u1 = await undoing_presence.run(
        UndoInput(SessionId(SID)), store=run.store, locks=run.locks, log=UndoLog(rec)
    )
    assert u1 == Restored(True, [C1, C3, "Player"], 10, 1)
    u2 = await undoing_presence.run(
        UndoInput(SessionId(SID)), store=run.store, locks=run.locks, log=UndoLog(rec)
    )
    assert u2 == Restored(True, [C1, C2, C3, "Player"], 11, 0)
    final = run.read()
    assert final.front_state == initial.front_state
    assert rec.undo_entries[-1] == PresenceUndoRecord(SessionId(SID), True, "", 3)


async def test_update_session_setup_changes_noop_and_refusals(tmp_path: Path) -> None:
    run, rec, initial = seeded_s24(tmp_path)
    presets = Presets(frozenset({PRESET_ANA}))

    async def call_setup(
        *,
        characters: dict[ActorId, Character] | None = None,
        scene_present: list[ActorId | str] | None = None,
        directives: str | None = None,
        preset_map: dict[ActorId, PresetName] | None = None,
        controlled: ActorId | None = None,
        expected_revision: int | None = None,
    ) -> SetupOutput:
        current = run.read()
        scene = deepcopy(current.scene)
        if scene_present is not None:
            scene.present_characters = [
                "Player" if item == "Player" else ActorId(item) for item in scene_present
            ]
        return await updating_setup.run(
            SetupInput(
                SessionId(SID),
                deepcopy(current.characters) if characters is None else characters,
                scene,
                current.narrator_directives if directives is None else directives,
                dict(current.character_preset_ids) if preset_map is None else preset_map,
                current.control.controlled_character_id if controlled is None else controlled,
                current.revision if expected_revision is None else expected_revision,
            ),
            store=run.store,
            locks=run.locks,
            presets=presets,
            log=SetupLog(rec),
            output_filter=Passthrough(),
            new_operation_id=lambda: "op-setup",
        )

    # Case 13: no change -> changed=False, nothing saved or logged
    before_bytes = run.store.path(f"sessions/{SID}/state.json").read_bytes()
    noop = await call_setup()
    assert noop.changed is False
    assert run.store.path(f"sessions/{SID}/state.json").read_bytes() == before_bytes
    assert rec.setup_entries == []

    # Case 12: directives only
    out12 = await call_setup(directives="New tone.")
    assert out12.changed is True
    assert rec.setup_entries[-1] == SetupChangeRecord(
        SessionId(SID), 8, ("narrator_directives",), 3
    )

    # Case 14: scene presence through setup reconciles fronts WITHOUT adding presence_edit_stack
    out14 = await call_setup(scene_present=["C1", "C3", "Player"])
    assert out14.changed is True
    saved14 = run.read()
    assert saved14.front_state.decisions[0].status == "invalidated"
    assert saved14.presence_edit_stack == []
    assert rec.setup_entries[1].fields == ("scene",)

    # Case 16: directives, presets, controlled in fixed order
    out16 = await call_setup(
        directives="Updated.",
        preset_map={C1: PRESET_ANA},
        controlled=C3,
    )
    assert out16.changed is True
    assert rec.setup_entries[2].fields == (
        "narrator_directives",
        "character_preset_ids",
        "controlled_character_id",
    )

    # Case 17 & 18 refusals write nothing
    stable_bytes = run.store.path(f"sessions/{SID}/state.json").read_bytes()
    reordered = {key: initial.characters[key] for key in (C2, C1, C3)}
    with pytest.raises(ValueError, match="IDs and order cannot be changed"):
        await call_setup(characters=reordered)
    with pytest.raises(ValueError, match="controlled character must exist"):
        await call_setup(controlled=ActorId("C9"))
    with pytest.raises(ValueError, match="only refer to a session character"):
        await call_setup(preset_map={ActorId("C9"): PRESET_ANA})
    with pytest.raises(ValueError, match="only be linked once"):
        await call_setup(preset_map={C1: PRESET_ANA, C3: PRESET_ANA})
    with pytest.raises(ValueError, match="Character source was not found"):
        await call_setup(preset_map={C1: PresetName("missing-preset")})
    with pytest.raises(ValueError, match='exactly one "Player" marker'):
        await call_setup(scene_present=["C1", "C3"])
    with pytest.raises(PresenceRevisionConflictError, match="modified concurrently"):
        await call_setup(expected_revision=1)
    assert run.store.path(f"sessions/{SID}/state.json").read_bytes() == stable_bytes
