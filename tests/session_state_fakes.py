"""Finite schema35 fixtures, not a production decoder or old-runtime import.

The two sides are authored explicitly: no asdict/Any encoder and no arbitrary input
parser hidden in the fake. The decoder accepts only the supplied complete documents.
Wire/anchor expectations: docs/design/session-schema.md, schema35/checkpoint5.
"""

import asyncio
from copy import deepcopy
from dataclasses import dataclass
from typing import Self

import pytest

from backend_logic.sessions.state.contracts import (
    ControlOwnership,
    SessionId,
    SessionState,
)
from backend_logic.sessions.state.decode import run as decoding
from backend_logic.sessions.state.decode.pipeline import Pipe as DecodePipe
from backend_logic.sessions.state.extensions import PluginDocuments
from backend_logic.sessions.state.history import (
    HistoryRecord,
    InputHistory,
    InputRecord,
    UndoSnapshot,
    WatcherState,
)
from backend_logic.storage.files import JsonValue
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.characters.disposition import Dispositions
from backend_logic.world.characters.perspective import Perspective
from backend_logic.world.fronts.contracts import FrontState
from backend_logic.world.physical.contracts import DurableState
from backend_logic.world.scene.contracts import Scene


@dataclass
class Case:
    document: dict[str, JsonValue]
    state: SessionState


def case(identity: str, revision: int, private_text: str) -> Case:
    actor = ActorId("C1")
    scene = Scene("Harbor", "night", [actor, "Player"], {}, {}, {})
    body = Body("Ada", "traveler", "coat")
    fronts = FrontState(0, [], [], [], None)
    snapshot = UndoSnapshot(
        scene=deepcopy(scene),
        turns_since_injected_event=0,
        bodies={actor: deepcopy(body)},
        moods={actor: "calm"},
        plugins=PluginDocuments({"fixture": {"note": private_text}}),
        perspectives={},
        dispositions=Dispositions({}),
        narrative_tick=0,
        direction=None,
        durable_state=DurableState(),
        front_state=deepcopy(fronts),
        presence_edits=[],
        watcher=WatcherState(0, -999, False),
    )
    history = HistoryRecord(actor, private_text, "thought", False, None, "whisper")
    state = SessionState(
        session_id=SessionId(identity),
        characters={actor: Character(Mind("Ada", "careful", [private_text], "calm"), body)},
        control=ControlOwnership(actor),
        scene=scene,
        history=InputHistory(0, [InputRecord(1, snapshot, None, [history])]),
        created_at="2026-10-14T10:00:00+00:00",
        narrator_directives="A quiet encounter.",
        story_summary="",
        revision=revision,
        plugin_state=PluginDocuments({"fixture": {"note": private_text}}),
        compaction_stack=[],
        character_preset_ids={},
        scenario_source_id="harbor",
        presence_edit_stack=[],
        character_perspectives={actor: Perspective(1, 1, {}, [private_text], "", 1)},
        turns_since_injected_event=1,
        direction=None,
        narrative_tick=1,
        watcher=WatcherState(0, -999, False),
        dispositions=Dispositions({}),
        durable_state=DurableState(),
        front_state=fronts,
        schema_version=35,
    )
    scene_wire: dict[str, JsonValue] = {
        "location": "Harbor",
        "time_of_day": "night",
        "present_characters": ["C1", "Player"],
        "physical_facts": {},
        "zones": {},
        "positions": {},
    }
    fronts_wire: dict[str, JsonValue] = {
        "revision": 0,
        "fronts": [],
        "events": [],
        "decisions": [],
        "scheduler_cursor": None,
    }
    body_wire: dict[str, JsonValue] = {
        "name": "Ada",
        "physical_description": "traveler",
        "outfit": "coat",
    }
    record_wire: dict[str, JsonValue] = {
        "speaker": "C1",
        "content": private_text,
        "content_type": "thought",
        "input_transformed": False,
        "audience": None,
        "audience_origin": "whisper",
    }
    before_wire: dict[str, JsonValue] = {
        "scene": deepcopy(scene_wire),
        "turns_since_injected_event": 0,
        "bodies": {"C1": deepcopy(body_wire)},
        "moods": {"C1": "calm"},
        "plugins": {"fixture": {"note": private_text}},
        "perspectives": {},
        "dispositions": {"per_dyad": {}},
        "narrative_tick": 0,
        "direction": None,
        "durable_state": {"physical_entities": {}},
        "front_state": deepcopy(fronts_wire),
        "presence_edits": [],
        "watcher": {
            "quiet_turns": 0,
            "last_intervention_tick": -999,
            "silence_spent": False,
        },
    }
    document: dict[str, JsonValue] = {
        "session_id": identity,
        "characters": {
            "C1": {
                "mind": {
                    "name": "Ada",
                    "personality": "careful",
                    "knowledge": [private_text],
                    "current_mood": "calm",
                },
                "body": body_wire,
            }
        },
        "player": {"controlled_character_id": "C1"},
        "scene": scene_wire,
        "history": {
            "compacted_through": 0,
            "inputs": [
                {
                    "turn_number": 1,
                    "before": before_wire,
                    "automatic_compaction_checkpoint_id": None,
                    "records": [record_wire],
                }
            ],
        },
        "created_at": "2026-10-14T10:00:00+00:00",
        "narrator_directives": "A quiet encounter.",
        "story_summary": "",
        "revision": revision,
        "plugin_state": {"fixture": {"note": private_text}},
        "compaction_stack": [],
        "character_preset_ids": {},
        "scenario_source_id": "harbor",
        "presence_edit_stack": [],
        "character_perspectives": {
            "C1": {
                "initialized_turn": 1,
                "processed_through_turn": 1,
                "people": {},
                "recent_memory": [private_text],
                "memory_summary": "",
                "memory_through_turn": 1,
            }
        },
        "turns_since_injected_event": 1,
        "roteiro": None,
        "narrative_tick": 1,
        "watcher_quiet_turns": 0,
        "watcher_last_intervention_tick": -999,
        "watcher_silence_spent": False,
        "dispositions": {"per_dyad": {}},
        "durable_state": {"physical_entities": {}},
        "front_state": fronts_wire,
        "schema_version": 35,
    }
    return Case(document, state)


def install_decoder(
    monkeypatch: pytest.MonkeyPatch,
    cases: tuple[Case, ...],
    locks: LockRegistry,
    entered: asyncio.Event,
) -> None:
    class FiniteDecoder(DecodePipe):
        def decode_current_record(self) -> Self:
            initial = self.container.input
            if initial is None:
                raise RuntimeError("Finite decoder requires its real input")
            assert locks.session(initial.expected_identity).locked()
            entered.set()
            for candidate in cases:
                if initial.document == candidate.document:
                    self.container.state = deepcopy(candidate.state)
                    return self
            raise ValueError("Document outside finite rehearsal fixtures")

    monkeypatch.setattr(decoding, "Pipe", FiniteDecoder)
