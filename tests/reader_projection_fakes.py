"""Finite schema36 projection fixtures, not a second projector.

docs/design/session-schema.md: text rows inherit their enclosing input's number;
anchors and empty-input markers never enter the reader projection.
"""

from copy import deepcopy
from dataclasses import dataclass
from typing import Literal, Self

import pytest
from session_state_fakes import Case, case

from backend_logic.sessions.reader import contracts as view
from backend_logic.sessions.reader.project import run as projection
from backend_logic.sessions.reader.project.contracts import EventProjection, Scope
from backend_logic.sessions.reader.project.pipeline import Pipe
from backend_logic.sessions.state.history import HistoryRecord, InputHistory, InputRecord
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.characters.perspective import PersonView, Perspective
from backend_logic.world.fronts.contracts import FrontEvent, PendingDecision


def _object(value: JsonValue) -> dict[str, JsonValue]:
    assert isinstance(value, dict)
    return value


def _array(value: JsonValue) -> list[JsonValue]:
    assert isinstance(value, list)
    return value


@dataclass
class ProjectionCase:
    canonical: Case
    scope: Scope
    history: list[view.ReaderHistory]
    occurrences: EventProjection
    scene: view.ReaderScene
    decisions: list[view.ReaderDecision]


def projection_case(identity: str, revision: int, own_thought: str) -> ProjectionCase:
    sample = case(identity, revision, own_thought)
    actor, other = ActorId("C1"), ActorId("C2")
    other_body = Body("Bea", "observer", "jacket")
    other_body_wire: dict[str, JsonValue] = {
        "name": "Bea",
        "physical_description": "observer",
        "outfit": "jacket",
    }
    sample.state.characters[other] = Character(
        Mind("Bea", "quiet", ["other-private"], "calm"), other_body
    )
    _object(sample.document["characters"])["C2"] = {
        "mind": {
            "name": "Bea",
            "personality": "quiet",
            "knowledge": ["other-private"],
            "current_mood": "calm",
        },
        "body": other_body_wire,
    }
    sample.state.scene.present_characters = [actor, other, "Player"]
    _object(sample.document["scene"])["present_characters"] = ["C1", "C2", "Player"]
    first = sample.state.history.inputs[0]
    first.before.scene.present_characters = [actor, other, "Player"]
    first.before.bodies[other] = deepcopy(other_body)
    first.before.moods[other] = "calm"
    inputs = _array(_object(sample.document["history"])["inputs"])
    first_wire = _object(inputs[0])
    first_before_wire = _object(first_wire["before"])
    _object(first_before_wire["scene"])["present_characters"] = ["C1", "C2", "Player"]
    _object(first_before_wire["bodies"])["C2"] = deepcopy(other_body_wire)
    _object(first_before_wire["moods"])["C2"] = "calm"
    before = deepcopy(first.before)
    before.narrative_tick = 1
    before.turns_since_injected_event = 1
    before.perspectives = deepcopy(sample.state.character_perspectives)
    sample.state.history.inputs.append(
        InputRecord(
            2,
            before,
            None,
            [HistoryRecord(other, "other-private", "thought", False, None, "whisper")],
        )
    )
    second_before_wire = deepcopy(first_before_wire)
    second_before_wire.update(
        {
            "narrative_tick": 1,
            "turns_since_injected_event": 1,
            "perspectives": deepcopy(sample.document["character_perspectives"]),
        }
    )
    inputs.append(
        {
            "turn_number": 2,
            "before": second_before_wire,
            "automatic_compaction_checkpoint_id": None,
            "records": [
                {
                    "speaker": "C2",
                    "content": "other-private",
                    "content_type": "thought",
                    "input_transformed": False,
                    "audience": None,
                    "audience_origin": "whisper",
                }
            ],
        }
    )
    sample.state.character_perspectives[other] = Perspective(1, 2, {}, ["other-private"], "", 2)
    _object(sample.document["character_perspectives"])["C2"] = {
        "initialized_turn": 1,
        "processed_through_turn": 2,
        "people": {},
        "recent_memory": ["other-private"],
        "memory_summary": "",
        "memory_through_turn": 2,
    }
    sample.state.narrative_tick = 2
    sample.state.turns_since_injected_event = 2
    sample.document["narrative_tick"] = 2
    sample.document["turns_since_injected_event"] = 2
    sample.state.front_state.revision = 1
    sample.state.front_state.events = [
        FrontEvent(
            "event0",
            None,
            [],
            "observation",
            [],
            "A knock.",
            "A knock at the harbor.",
            [actor],
            [],
            2,
        )
    ]
    sample.state.front_state.decisions = [
        PendingDecision("decision0", None, actor, "Respond?", ["event0"], "pending", None, "")
    ]
    front_wire = _object(sample.document["front_state"])
    front_wire.update(
        {
            "revision": 1,
            "events": [
                {
                    "event_id": "event0",
                    "origin_front_id": None,
                    "affected_front_ids": [],
                    "event_kind": "observation",
                    "physical_changes": [],
                    "content": "A knock.",
                    "public_reference": "A knock at the harbor.",
                    "witness_ids": ["C1"],
                    "delivered_front_ids": [],
                    "turn_number": 2,
                }
            ],
            "decisions": [
                {
                    "decision_id": "decision0",
                    "front_id": None,
                    "actor_id": "C1",
                    "question": "Respond?",
                    "depends_on": ["event0"],
                    "status": "pending",
                    "resolution_event_id": None,
                    "reason": "",
                }
            ],
        }
    )
    return ProjectionCase(
        sample,
        Scope(
            {actor: "Ada", other: "Bea"},
            {other: PersonView(None, "an unfamiliar person", 0)},
            {actor: "Ada", other: "an unfamiliar person"},
            view.ReaderActor(actor, "Ada"),
            None,
            [actor, other],
        ),
        [view.ReaderHistory(1, "Ada", actor, own_thought, "thought", None, "whisper", False)],
        EventProjection(
            [
                view.ReaderEvent(
                    "event0", "A knock at the harbor.", None, "observation", "A knock.", ["Ada"], 2
                )
            ],
            [],
            {"event0": "A knock at the harbor."},
        ),
        view.ReaderScene("Harbor", "night", ["Ada", "an unfamiliar person"], {}, {}),
        [view.ReaderDecision("decision0", "Respond?", ["A knock at the harbor."])],
    )


def textless_projection_case(
    mode: Literal["invisible", "recordless", "compacted-empty"],
) -> ProjectionCase:
    """Finite cases for schema33's deliberate departure from projected-text canUndo.

    These exercise materialization/context wiring, not the unfinished privacy projector.
    The retained event is still visible; no history marker substitutes for absent text.
    """
    fixture = projection_case("alpha", 3, "own")
    state, document = fixture.canonical.state, fixture.canonical.document
    history = _object(document["history"])
    inputs = _array(history["inputs"])
    if mode == "invisible":
        state.history.inputs[0].records[0].speaker = ActorId("C2")
        state.history.inputs[0].records[0].content = "other-private"
        first_text = _object(_array(_object(inputs[0])["records"])[0])
        first_text["speaker"] = "C2"
        first_text["content"] = "other-private"
    elif mode == "recordless":
        for item in state.history.inputs:
            item.records = []
        for item_wire in inputs:
            _object(item_wire)["records"] = []
    else:
        state.history = InputHistory(2, [])
        document["history"] = {"compacted_through": 2, "inputs": []}
    fixture.history = []
    return fixture


def install_projection(monkeypatch: pytest.MonkeyPatch, cases: tuple[ProjectionCase, ...]) -> None:
    class FiniteProjection(Pipe):
        def fixture(self) -> ProjectionCase:
            initial = self.container.input
            if initial is None:
                raise RuntimeError("Projection fixture requires real input")
            for candidate in cases:
                if (
                    initial.state == candidate.canonical.state
                    and initial.viewer_id == candidate.scope.viewer.routing_id
                ):
                    return candidate
            raise ValueError("Input outside finite projection fixtures")

        def prepare_scope(self) -> Self:
            self.container.scope = deepcopy(self.fixture().scope)
            return self

        def project_history(self) -> Self:
            fixture = self.fixture()
            assert self.container.scope == fixture.scope
            self.container.history = deepcopy(fixture.history)
            return self

        def project_events(self) -> Self:
            fixture = self.fixture()
            assert self.container.history == fixture.history
            self.container.occurrences = deepcopy(fixture.occurrences)
            return self

        def project_scene(self) -> Self:
            fixture = self.fixture()
            assert self.container.occurrences == fixture.occurrences
            self.container.scene = deepcopy(fixture.scene)
            return self

        def project_decisions(self) -> Self:
            fixture = self.fixture()
            assert self.container.scene == fixture.scene
            assert self.container.occurrences is not None
            assert self.container.occurrences.visible_sources == {
                "event0": "A knock at the harbor."
            }
            self.container.decisions = deepcopy(fixture.decisions)
            return self

    monkeypatch.setattr(projection, "Pipe", FiniteProjection)
