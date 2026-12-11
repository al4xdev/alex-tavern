"""Session lifecycle tests (`start`, `fork`, `delete`, `list`; S26 spec 1..9)."""

from copy import deepcopy
from pathlib import Path

import pytest
from test_compaction_restore import Harness

from backend_logic.catalog.presets.contracts import PresetName, PresetView
from backend_logic.catalog.presets.read import run as reading_preset
from backend_logic.catalog.presets.read.contracts import Input as ReadPresetInput
from backend_logic.catalog.scenarios.contracts import PhysicalEntityDefinition
from backend_logic.sessions.delete import run as deleting_session
from backend_logic.sessions.delete.contracts import Input as DeleteInput
from backend_logic.sessions.fork import run as forking_session
from backend_logic.sessions.fork.contracts import Input as ForkInput
from backend_logic.sessions.list import run as listing_sessions
from backend_logic.sessions.list.contracts import Input as ListInput
from backend_logic.sessions.start import run as starting_session
from backend_logic.sessions.start.candidate import run as start_candidate
from backend_logic.sessions.start.committed import run as start_committed
from backend_logic.sessions.start.contracts import (
    ContractWarningRecord,
    PresetReader,
    ScenarioNotFoundError,
    Setup,
)
from backend_logic.sessions.start.contracts import (
    Input as StartInput,
)
from backend_logic.sessions.start.request import run as start_request
from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.sessions.state.history import CompactionEntry
from backend_logic.sessions.state.load import run as loading_state
from backend_logic.sessions.state.schema import SESSION_SCHEMA_VERSION
from backend_logic.storage.files import FileStore
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.physical.contracts import ActorEntity, PhysicalValue
from backend_logic.world.scene.contracts import Scene

ASSETS_ROOT = Path(__file__).resolve().parents[1] / "backend_logic" / "assets"


class CatalogPresets:
    def __init__(self, store: FileStore, assets: FileStore, locks: LockRegistry) -> None:
        self.store = store
        self.assets = assets
        self.locks = locks

    async def read(self, name: PresetName) -> PresetView | None:
        try:
            return await reading_preset.run(
                ReadPresetInput(name),
                store=self.store,
                assets=self.assets,
                locks=self.locks,
            )
        except FileNotFoundError, LookupError:
            return None


def _characters() -> dict[ActorId, Character]:
    return {
        ActorId("C1"): Character(
            Mind("Ana", "guarded", [], "suspicious"), Body("Ana", "plain", "plain")
        ),
        ActorId("C2"): Character(
            Mind("Bruno", "impatient", [], "restless"), Body("Bruno", "plain", "plain")
        ),
    }


def _scene(*, present: list[ActorId | str] | None = None) -> Scene:
    items: list[ActorId | str] = [] if present is None else present
    return Scene(
        location="A wooden tavern.",
        time_of_day="evening",
        present_characters=["Player" if item == "Player" else ActorId(str(item)) for item in items],
        physical_facts={"lighting": "candlelight", "weather": "rain"},
        zones={},
        positions={},
    )


async def test_start_explicit_and_default_builtin_scenario(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    assets = FileStore(ASSETS_ROOT)
    presets = CatalogPresets(run.store, assets, run.locks)
    warnings: list[ContractWarningRecord] = []

    class Log:
        def record(self, entry: ContractWarningRecord) -> None:
            warnings.append(entry)

    # Case 1: explicit characters + scene with empty present_characters defaults to all present
    sid1 = await starting_session.run(
        StartInput(
            characters=_characters(),
            scene=_scene(),
            narrator_directives="Keep grounded.",
        ),
        store=run.store,
        locks=run.locks,
        assets=assets,
        presets=presets,
        new_session_id=lambda: SessionId("aaaaaaaa"),
        now=lambda: "2026-01-01T00:00:00+00:00",
        warning_log=Log(),
    )
    assert sid1 == "aaaaaaaa"
    loaded1 = loading_state.run(sid1, store=run.store).state
    assert loaded1 is not None
    assert loaded1.schema_version == SESSION_SCHEMA_VERSION
    assert loaded1.revision == 0
    assert loaded1.control.controlled_character_id == "C1"
    assert loaded1.scene.present_characters == [ActorId("C1"), ActorId("C2"), "Player"]
    assert loaded1.history.inputs == []
    assert loaded1.compaction_stack == []
    assert loaded1.presence_edit_stack == []
    assert loaded1.character_preset_ids == {}
    assert loaded1.durable_state.physical_entities == {}
    assert loaded1.narrator_directives == "Keep grounded."
    assert not warnings
    assert not (run.store.root / "scenarios").exists()

    # Case 2: default builtin scenario (thorn-lyra) loads presets and bootstraps physical entities
    sid2 = await starting_session.run(
        StartInput(),
        store=run.store,
        locks=run.locks,
        assets=assets,
        presets=presets,
        new_session_id=lambda: SessionId("bbbbbbbb"),
        now=lambda: "2026-01-02T00:00:00+00:00",
        warning_log=Log(),
    )
    loaded2 = loading_state.run(sid2, store=run.store).state
    assert loaded2 is not None
    assert loaded2.characters[ActorId("C1")].mind.name == "Thorn"
    assert loaded2.characters[ActorId("C2")].mind.name == "Lyra"
    assert loaded2.character_preset_ids == {
        ActorId("C1"): PresetName("thorn-lyra-c1"),
        ActorId("C2"): PresetName("thorn-lyra-c2"),
    }
    door = loaded2.durable_state.physical_entities["thorn-lyra-main-hall-door"]
    assert door.registered_turn_number == 0
    assert door.registered_update_id == "scenario-bootstrap:thorn-lyra-main-hall-door"


async def test_start_named_scenario_fills_request_omissions(tmp_path: Path) -> None:
    """Ref main.py:507-603: setup.js sends characters+scene with scenario_name."""
    run = Harness(tmp_path)
    assets = FileStore(ASSETS_ROOT)
    presets = CatalogPresets(run.store, assets, run.locks)

    async def start(initial: StartInput, sid: str) -> SessionState:
        session_id = await starting_session.run(
            initial,
            store=run.store,
            locks=run.locks,
            assets=assets,
            presets=presets,
            new_session_id=lambda: SessionId(sid),
            now=lambda: "2026-01-07T00:00:00+00:00",
        )
        loaded = loading_state.run(session_id, store=run.store).state
        assert loaded is not None
        return loaded

    # Omitted physical_entities come from the named scenario even with a custom cast.
    named = await start(
        StartInput(characters=_characters(), scene=_scene(), scenario_name="thorn-lyra"),
        "named001",
    )
    assert named.scenario_source_id == "thorn-lyra"
    assert list(named.durable_state.physical_entities) == ["thorn-lyra-main-hall-door"]
    assert named.character_preset_ids == {
        ActorId("C1"): PresetName("thorn-lyra-c1"),
        ActorId("C2"): PresetName("thorn-lyra-c2"),
    }
    assert named.characters[ActorId("C1")].mind.name == "Ana"

    # A supplied (even empty) manifest wins over the scenario's.
    explicit = await start(
        StartInput(
            characters=_characters(),
            scene=_scene(),
            scenario_name="thorn-lyra",
            physical_entities=[],
        ),
        "named002",
    )
    assert explicit.durable_state.physical_entities == {}

    # A user scenario shadows the builtin of the same name (ref load_scenario).
    authored = assets.read_json("scenarios/thorn-lyra.json")
    assert isinstance(authored, dict)
    authored["narrator_directives"] = "User copy."
    run.store.write_json("scenarios/thorn-lyra.json", authored)
    shadowed = await start(StartInput(scenario_name="thorn-lyra"), "named003")
    assert shadowed.narrator_directives == "User copy."

    with pytest.raises(ScenarioNotFoundError, match="Scenario 'missing' not found."):
        await start(StartInput(scenario_name="missing"), "named004")
    assert not run.store.path("sessions/named004").exists()


async def test_start_borrow_scene_validation_presets_and_bootstrap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path)
    assets = FileStore(ASSETS_ROOT)
    presets = CatalogPresets(run.store, assets, run.locks)

    # Case 3: custom characters without scene borrows thorn-lyra location/facts, skips durable
    sid3 = await starting_session.run(
        StartInput(
            characters=_characters(),
            controlled_character_id=ActorId("C2"),
        ),
        store=run.store,
        locks=run.locks,
        assets=assets,
        presets=presets,
        new_session_id=lambda: SessionId("cccccccc"),
        now=lambda: "2026-01-03T00:00:00+00:00",
    )
    loaded3 = loading_state.run(sid3, store=run.store).state
    assert loaded3 is not None
    assert "Old Mork's Tavern" in loaded3.scene.location
    assert loaded3.scene.present_characters == [ActorId("C1"), ActorId("C2"), "Player"]
    assert loaded3.control.controlled_character_id == "C2"
    assert loaded3.durable_state.physical_entities == {}

    # Out-of-order present_characters -> ValueError
    with pytest.raises(ValueError):
        await starting_session.run(
            StartInput(characters=_characters(), scene=_scene(present=["C2", "C1", "Player"])),
            store=run.store,
            locks=run.locks,
            assets=assets,
            presets=presets,
            new_session_id=lambda: SessionId("badpres1"),
            now=lambda: "2026-01-03T00:00:00+00:00",
        )

    # Ref main.py `if req.characters`: an empty mapping is an omission, so the
    # request falls back to the first builtin scenario instead of failing.
    sid_empty = await starting_session.run(
        StartInput(characters={}),
        store=run.store,
        locks=run.locks,
        assets=assets,
        presets=presets,
        new_session_id=lambda: SessionId("emptychr"),
        now=lambda: "2026-01-03T00:00:00+00:00",
    )
    loaded_empty = loading_state.run(sid_empty, store=run.store).state
    assert loaded_empty is not None
    assert loaded_empty.characters[ActorId("C1")].mind.name == "Thorn"

    # Only a wrapper of the request seam (the former session.start) can still hand the
    # start no characters; the core rejects it.
    core_request = start_request.run

    async def empty_cast(
        initial: StartInput,
        *,
        store: FileStore,
        locks: LockRegistry,
        assets: FileStore,
        presets: PresetReader,
    ) -> Setup:
        setup = await core_request(
            initial, store=store, locks=locks, assets=assets, presets=presets
        )
        setup.characters = {}
        return setup

    monkeypatch.setattr(start_request, "run", empty_cast)
    with pytest.raises(ValueError, match="The session needs at least one character."):
        await starting_session.run(
            StartInput(characters=_characters(), scene=_scene()),
            store=run.store,
            locks=run.locks,
            assets=assets,
            presets=presets,
            new_session_id=lambda: SessionId("badchar1"),
            now=lambda: "2026-01-03T00:00:00+00:00",
        )
    monkeypatch.undo()
    assert not run.store.path("sessions/badchar1").exists()

    # Unknown controlled fallback -> C1
    sid_fb = await starting_session.run(
        StartInput(
            characters=_characters(),
            scene=_scene(),
            controlled_character_id=ActorId("C9"),
        ),
        store=run.store,
        locks=run.locks,
        assets=assets,
        presets=presets,
        new_session_id=lambda: SessionId("fallback"),
        now=lambda: "2026-01-03T00:00:00+00:00",
    )
    loaded_fb = loading_state.run(sid_fb, store=run.store).state
    assert loaded_fb is not None and loaded_fb.control.controlled_character_id == "C1"

    # Case 4: valid presets + sorted physical bootstrap entities, plus invalid preset rejections
    sid4 = await starting_session.run(
        StartInput(
            characters=_characters(),
            scene=_scene(),
            character_preset_ids={ActorId("C1"): PresetName("thorn-lyra-c1")},
            physical_entities=[
                PhysicalEntityDefinition("C2", "actor.c2", "actor", None, {"vitality": "active"}),
                PhysicalEntityDefinition(
                    "obj-lantern",
                    "tavern.lantern",
                    "object",
                    "tavern.main",
                    {"integrity": "intact"},
                ),
                PhysicalEntityDefinition("C1", "actor.c1", "actor", None, {"vitality": "active"}),
            ],
        ),
        store=run.store,
        locks=run.locks,
        assets=assets,
        presets=presets,
        new_session_id=lambda: SessionId("dddddddd"),
        now=lambda: "2026-01-04T00:00:00+00:00",
    )
    loaded4 = loading_state.run(sid4, store=run.store).state
    assert loaded4 is not None
    assert list(loaded4.durable_state.physical_entities) == ["C1", "C2", "obj-lantern"]
    assert (
        loaded4.durable_state.physical_entities["obj-lantern"].registered_update_id
        == "scenario-bootstrap:obj-lantern"
    )

    for bad_links in (
        {ActorId("C9"): PresetName("thorn-lyra-c1")},
        {ActorId("C1"): PresetName("thorn-lyra-c1"), ActorId("C2"): PresetName("thorn-lyra-c1")},
        {ActorId("C1"): PresetName("missing-preset")},
    ):
        with pytest.raises(ValueError):
            await starting_session.run(
                StartInput(
                    characters=_characters(), scene=_scene(), character_preset_ids=bad_links
                ),
                store=run.store,
                locks=run.locks,
                assets=assets,
                presets=presets,
                new_session_id=lambda: SessionId("badlink1"),
                now=lambda: "2026-01-04T00:00:00+00:00",
            )
    assert not run.store.path("sessions/badlink1").exists()


async def test_start_ontology_warning_and_seams(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = Harness(tmp_path)
    assets = FileStore(ASSETS_ROOT)
    presets = CatalogPresets(run.store, assets, run.locks)
    warnings: list[ContractWarningRecord] = []

    class Log:
        def record(self, entry: ContractWarningRecord) -> None:
            warnings.append(entry)

    # Case 5: operator ontology warning recorded when directives mention "the player"
    sid5 = await starting_session.run(
        StartInput(
            characters=_characters(),
            scene=_scene(),
            narrator_directives="Remember the player controls C1.",
        ),
        store=run.store,
        locks=run.locks,
        assets=assets,
        presets=presets,
        new_session_id=lambda: SessionId("eeeeeeee"),
        now=lambda: "2026-01-05T00:00:00+00:00",
        warning_log=Log(),
    )
    assert warnings == [ContractWarningRecord(sid5, ("the player",))]

    # Case 6: seam order request -> candidate -> committed, and invalid candidate abort
    order: list[str] = []
    caller_input = StartInput(
        characters=_characters(), scene=_scene(), narrator_directives="Caller."
    )
    core_request = start_request.run

    async def on_start(
        initial: StartInput,
        *,
        store: FileStore,
        locks: LockRegistry,
        assets: FileStore,
        presets: PresetReader,
    ) -> Setup:
        order.append("session.start")
        setup = await core_request(
            initial, store=store, locks=locks, assets=assets, presets=presets
        )
        setup.narrator_directives = "From start."
        return setup

    async def on_before(candidate: SessionState) -> SessionState:
        order.append("session.before_commit")
        assert candidate.narrator_directives == "From start." and candidate.revision == 0
        assert not run.store.path(f"sessions/{candidate.session_id}").exists()
        candidate.narrator_directives = "From hook."
        return candidate

    async def on_after(committed: SessionState) -> None:
        order.append("session.after_commit")
        assert committed.narrator_directives == "From hook."
        assert run.store.path(f"sessions/{committed.session_id}/state.json").exists()

    monkeypatch.setattr(start_request, "run", on_start)
    monkeypatch.setattr(start_candidate, "run", on_before)
    monkeypatch.setattr(start_committed, "run", on_after)

    sid6 = await starting_session.run(
        caller_input,
        store=run.store,
        locks=run.locks,
        assets=assets,
        presets=presets,
        new_session_id=lambda: SessionId("ffffffff"),
        now=lambda: "2026-01-06T00:00:00+00:00",
    )
    assert order == ["session.start", "session.before_commit", "session.after_commit"]
    assert caller_input.narrator_directives == "Caller."
    loaded6 = loading_state.run(sid6, store=run.store).state
    assert loaded6 is not None and loaded6.narrator_directives == "From hook."
    monkeypatch.undo()

    # A candidate with incomplete actor coverage aborts before publish and skips committed
    after_called = False

    async def on_bad_before(candidate: SessionState) -> SessionState:
        candidate.durable_state.physical_entities["C1"] = ActorEntity(
            "C1",
            "actor.c1",
            None,
            0,
            "hook-bad",
            {"vitality": PhysicalValue("active", 0, "hook-bad", None)},
        )
        return candidate

    async def on_after_never(_committed: SessionState) -> None:
        nonlocal after_called
        after_called = True

    monkeypatch.setattr(start_candidate, "run", on_bad_before)
    monkeypatch.setattr(start_committed, "run", on_after_never)
    with pytest.raises(ValueError):
        await starting_session.run(
            StartInput(characters=_characters(), scene=_scene()),
            store=run.store,
            locks=run.locks,
            assets=assets,
            presets=presets,
            new_session_id=lambda: SessionId("badhook1"),
            now=lambda: "2026-01-06T00:00:00+00:00",
        )
    assert not after_called
    assert not run.store.path("sessions/badhook1").exists()


async def test_fork_delete_and_list_sessions(tmp_path: Path) -> None:
    run = Harness(tmp_path)
    seeded = run.seed()
    orig_id = seeded.session_id
    seeded.compaction_stack = [
        CompactionEntry(
            checkpoint_id="c000001",
            parent_id=None,
            trigger="manual",
            created_at="2026-01-01T00:00:00+00:00",
            cutoff_turn_number=2,
            max_turn_number=1,
            committed_revision=seeded.revision,
        )
    ]
    run.write(seeded)
    run.store.write_json(
        f"sessions/{orig_id}/backups/compaction.c000001.json",
        {"checkpoint_id": "c000001", "summary": "Earlier chat."},
    )
    run.store.write_json(
        f"sessions/{orig_id}/presentation.json",
        {"schema_version": 1, "operations": {}},
    )
    run.store.path(f"sessions/{orig_id}/debug.jsonl").write_text(
        '{"agent":"turn_input"}\n', encoding="utf-8"
    )
    orig_state_before = run.store.path(f"sessions/{orig_id}/state.json").read_bytes()

    # Case 7: fork copies state (rev=0) and checkpoints, excludes debug.jsonl and presentation.json
    fork_id = await forking_session.run(
        ForkInput(orig_id),
        store=run.store,
        locks=run.locks,
        new_session_id=lambda: SessionId("11111111"),
    )
    assert fork_id == SessionId("11111111")
    forked_state = loading_state.run(SessionId("11111111"), store=run.store).state
    assert forked_state is not None
    assert forked_state.session_id == "11111111"
    assert forked_state.revision == 0
    assert len(forked_state.history.inputs) == len(seeded.history.inputs)
    assert forked_state.compaction_stack == seeded.compaction_stack
    assert run.store.read_json("sessions/11111111/backups/compaction.c000001.json") == {
        "checkpoint_id": "c000001",
        "summary": "Earlier chat.",
    }
    assert not run.store.path("sessions/11111111/debug.jsonl").exists()
    assert not run.store.path("sessions/11111111/presentation.json").exists()
    assert run.store.path(f"sessions/{orig_id}/state.json").read_bytes() == orig_state_before
    assert (
        await forking_session.run(
            ForkInput(SessionId("ghost")),
            store=run.store,
            locks=run.locks,
            new_session_id=lambda: SessionId("22222222"),
        )
        is None
    )

    # Case 8: delete removes directory and returns True; missing returns False
    assert (
        await deleting_session.run(DeleteInput(orig_id), store=run.store, locks=run.locks) is True
    )
    assert not run.store.path(f"sessions/{orig_id}").exists()
    assert (
        await deleting_session.run(
            DeleteInput(SessionId("ghost")), store=run.store, locks=run.locks
        )
        is False
    )

    # Case 9: list orders newest first, marks schema!=35 incompatible, skips corrupt/empty dirs
    older = deepcopy(forked_state)
    older.session_id = SessionId("older001")
    older.created_at = "2026-01-01T00:00:00+00:00"
    run.write(older)

    newer = deepcopy(forked_state)
    newer.session_id = SessionId("newer001")
    newer.created_at = "2026-01-03T00:00:00+00:00"
    # Two records in one input so record count and input count differ.
    newer.history.inputs[-1].records.append(deepcopy(newer.history.inputs[-1].records[-1]))
    run.write(newer)

    incompat_doc = run.store.read_json("sessions/11111111/state.json")
    assert isinstance(incompat_doc, dict)
    incompat_doc["session_id"] = "incompat"
    incompat_doc["created_at"] = "2026-01-02T00:00:00+00:00"
    incompat_doc["schema_version"] = 99
    run.store.write_json("sessions/incompat/state.json", incompat_doc)

    # Remove fork_id ("11111111") so list only sees older, incompat, newer + corrupt + nodir
    assert (
        await deleting_session.run(
            DeleteInput(SessionId("11111111")), store=run.store, locks=run.locks
        )
        is True
    )
    corrupt_path = run.store.path("sessions/corrupt/state.json")
    corrupt_path.parent.mkdir(parents=True, exist_ok=True)
    corrupt_path.write_text("{not valid json", encoding="utf-8")
    run.store.path("sessions/nodir").mkdir(parents=True, exist_ok=True)

    listed = listing_sessions.run(ListInput(), store=run.store)
    assert [item.session_id for item in listed] == ["newer001", "incompat", "older001"]
    assert [item.compatible for item in listed] == [True, False, True]
    assert [item.schema_version for item in listed] == [
        SESSION_SCHEMA_VERSION,
        99,
        SESSION_SCHEMA_VERSION,
    ]
    # Ref store/sessions.py:193 counts history records, not inputs.
    expected_records = sum(len(item.records) for item in newer.history.inputs)
    assert listed[0].turn_count == expected_records
    assert expected_records != len(newer.history.inputs)
