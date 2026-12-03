"""Finite full documents at unresolved codecs, never a general serialization fallback.

docs/design/session-schema.md defines schema35/checkpoint5 groups, cutoff-1 floor,
one anchor per input and canonical hashes of the entire wire history object.
"""

import hashlib
import json
from copy import deepcopy
from dataclasses import dataclass
from typing import Self

import pytest
from session_state_fakes import Case, case

from backend_logic.sessions.compaction.checkpoint.contracts import Checkpoint
from backend_logic.sessions.compaction.checkpoint.encode import run as checkpoint_encoding
from backend_logic.sessions.compaction.checkpoint.encode.contracts import EncodedCheckpoint
from backend_logic.sessions.compaction.checkpoint.encode.pipeline import Pipe as CheckpointPipe
from backend_logic.sessions.state.encode import run as state_encoding
from backend_logic.sessions.state.encode.contracts import EncodedState
from backend_logic.sessions.state.encode.pipeline import Pipe as StatePipe
from backend_logic.sessions.state.history import CompactionEntry, InputHistory
from backend_logic.sessions.turn.publish.contracts import Input
from backend_logic.storage.files import JsonValue
from backend_logic.storage.locks import LockRegistry


@dataclass
class PublicationCase:
    initial: Input
    published: Case
    checkpoint_document: dict[str, JsonValue] | None
    before_document: dict[str, JsonValue]


def digest(value: JsonValue) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def publication_case(
    identity: str, *, compacted: bool, recordless: bool = False
) -> PublicationCase:
    fixture = case(identity, 4, "unspoken café memory")
    raw_history = fixture.document["history"]
    assert isinstance(raw_history, dict)
    raw_inputs = raw_history["inputs"]
    assert isinstance(raw_inputs, list) and isinstance(raw_inputs[0], dict)
    old_wire = deepcopy(raw_inputs[0])
    old = deepcopy(fixture.state.history.inputs[0])
    old_two = deepcopy(old)
    old_two.turn_number = 2
    old_two_wire = deepcopy(old_wire)
    old_two_wire["turn_number"] = 2
    owned = deepcopy(old)
    owned.turn_number = 3
    owned.before.narrative_tick = 2
    owned.automatic_compaction_checkpoint_id = "c000001" if compacted else None
    owned_wire = deepcopy(old_wire)
    owned_wire.update(
        {
            "turn_number": 3,
            "automatic_compaction_checkpoint_id": "c000001" if compacted else None,
        }
    )
    owned_before_wire = owned_wire["before"]
    assert isinstance(owned_before_wire, dict)
    owned_before_wire["narrative_tick"] = 2
    reply = deepcopy(owned.records[0])
    reply.content = "Night at the harbor."
    reply.content_type = "narration"
    reply.speaker = "Narrator"
    reply.audience = [fixture.state.control.controlled_character_id]
    reply.audience_origin = "cluster"
    owned_records_wire = owned_wire["records"]
    assert isinstance(owned_records_wire, list) and isinstance(owned_records_wire[0], dict)
    reply_wire = deepcopy(owned_records_wire[0])
    reply_wire.update(
        {
            "content": reply.content,
            "content_type": "narration",
            "speaker": "Narrator",
            "audience": [fixture.state.control.controlled_character_id],
            "audience_origin": "cluster",
        }
    )
    owned.records = [] if recordless else [owned.records[0], reply]
    owned_wire["records"] = [] if recordless else [owned_records_wire[0], reply_wire]
    fixture.state.history = InputHistory(
        1 if compacted else 0,
        [old_two, owned] if compacted else [old, old_two, owned],
    )
    fixture.document["history"] = {
        "compacted_through": 1 if compacted else 0,
        "inputs": [old_two_wire, owned_wire] if compacted else [old_wire, old_two_wire, owned_wire],
    }
    fixture.state.narrative_tick = 3
    fixture.document["narrative_tick"] = 3
    before_document = deepcopy(fixture.document)
    before_document.update(
        {
            "history": {"compacted_through": 0, "inputs": [old_wire, old_two_wire]},
            "revision": 3,
            "narrative_tick": 2,
            "turns_since_injected_event": 0,
            "character_perspectives": {},
        }
    )
    checkpoint: Checkpoint | None = None
    checkpoint_document: dict[str, JsonValue] | None = None
    if compacted:
        fixture.state.story_summary = "They waited by the harbor."
        fixture.document["story_summary"] = fixture.state.story_summary
        entry = CompactionEntry("c000001", None, "automatic", "2026-10-14T10:01:00Z", 2, 2, 4)
        fixture.state.compaction_stack = [entry]
        fixture.document["compaction_stack"] = [
            {
                "checkpoint_id": entry.checkpoint_id,
                "parent_id": None,
                "trigger": "automatic",
                "created_at": entry.created_at,
                "cutoff_turn_number": 2,
                "max_turn_number": 2,
                "committed_revision": 4,
            }
        ]
        checkpoint = Checkpoint(
            5,
            entry.checkpoint_id,
            None,
            "automatic",
            entry.created_at,
            3,
            2,
            2,
            InputHistory(0, [old, old_two]),
            digest({"compacted_through": 0, "inputs": [old_wire, old_two_wire]}),
            "",
            digest(""),
            digest({"compacted_through": 1, "inputs": [old_two_wire]}),
            digest(fixture.state.story_summary),
            [],
        )
        checkpoint_document = {
            "schema_version": 5,
            "checkpoint_id": entry.checkpoint_id,
            "parent_id": None,
            "trigger": "automatic",
            "created_at": entry.created_at,
            "base_revision": 3,
            "cutoff_turn_number": 2,
            "max_turn_number": 2,
            "before_history": {"compacted_through": 0, "inputs": [old_wire, old_two_wire]},
            "before_history_hash": checkpoint.before_history_hash,
            "before_story_summary": "",
            "before_story_summary_hash": checkpoint.before_story_summary_hash,
            "after_history_hash": checkpoint.after_history_hash,
            "after_story_summary_hash": checkpoint.after_story_summary_hash,
            "plugin_state_delta": [],
        }
    return PublicationCase(
        Input(fixture.state, 3, 3, deepcopy(owned.before), checkpoint),
        fixture,
        checkpoint_document,
        before_document,
    )


def install_encoders(
    monkeypatch: pytest.MonkeyPatch,
    fixture: PublicationCase,
    locks: LockRegistry,
) -> None:
    expected = deepcopy(fixture)

    class FiniteState(StatePipe):
        def validate_and_encode(self) -> Self:
            assert self.container.input == expected.published.state
            assert locks.session(expected.initial.candidate.session_id).locked()
            self.container.output = EncodedState(
                json.dumps(
                    expected.published.document,
                    ensure_ascii=False,
                ).encode()
            )
            return self

    class FiniteCheckpoint(CheckpointPipe):
        def validate_and_encode(self) -> Self:
            assert self.container.input == expected.initial.checkpoint
            assert expected.checkpoint_document is not None
            assert locks.session(expected.initial.candidate.session_id).locked()
            self.container.output = EncodedCheckpoint(
                json.dumps(
                    expected.checkpoint_document,
                    ensure_ascii=False,
                ).encode()
            )
            return self

    monkeypatch.setattr(state_encoding, "Pipe", FiniteState)
    monkeypatch.setattr(checkpoint_encoding, "Pipe", FiniteCheckpoint)
