"""Public-name wire -> typed proposals -> actual occurrence hearing, not prose truth."""

from copy import deepcopy
from dataclasses import replace
from typing import Literal

import pytest

from backend_logic.roles.director.response.perceptions import run as decoding
from backend_logic.roles.director.response.perceptions.contracts import Input
from backend_logic.roles.director.response.perceptions.pipeline import Pipe as DecodePipe
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.perception.scope.contracts import ProposedEvent, SourceIndex, Subject
from backend_logic.world.perception.scope.pipeline import Pipe as ScopePipe
from backend_logic.world.scene.contracts import Scene


def finite_references(pipe: DecodePipe) -> DecodePipe:
    initial = pipe.container.input
    assert initial is not None
    assert initial.canonical_names == {
        ActorId("C1"): "Ada",
        ActorId("C2"): "Bruno",
        ActorId("C3"): "Caio",
    }
    pipe.container.names = dict(initial.canonical_names)
    pipe.container.public_to_id = {name: actor for actor, name in initial.canonical_names.items()}
    pipe.container.present = set(initial.canonical_names)
    return pipe


def finite_decode(pipe: DecodePipe) -> DecodePipe:
    initial, names = pipe.container.input, pipe.container.public_to_id
    assert initial is not None and names is not None
    assert isinstance(initial.raw_events, list)
    assert initial.raw_events[0] is None
    proposals: list[ProposedEvent] = []
    for index, raw in enumerate(initial.raw_events):
        if raw is None:
            continue
        assert isinstance(raw, dict)
        if raw["event_kind"] == "unknown":
            assert raw["subject_id"] == "Ada"
            continue
        assert raw["event_kind"] == "observation"
        subject = raw["subject_id"]
        content = raw["content"]
        witnesses = raw["witness_ids"]
        assert subject in ("Caio", "Narrator")
        assert isinstance(content, str) and isinstance(witnesses, list)
        resolved: Subject = "Narrator" if subject == "Narrator" else names["Caio"]
        actors: list[ActorId] = []
        for witness in witnesses:
            assert isinstance(witness, str)
            actors.append(names[witness])
        proposals.append(
            ProposedEvent(SourceIndex(index), "observation", resolved, content, tuple(actors))
        )
    pipe.container.proposals = tuple(proposals)
    return pipe


def finite_select(pipe: ScopePipe) -> ScopePipe:
    initial = pipe.container.input
    assert initial is not None
    assert len(initial.proposals) in (2, 8)
    assert initial.proposals[0].source_index == 1
    pipe.container.selected = [
        replace(row, content=row.content.strip()) for row in initial.proposals[:6]
    ]
    return pipe


@pytest.mark.parametrize("finite", [True, False])
@pytest.mark.parametrize("graph", ["chain", "flat", "missing"])
@pytest.mark.parametrize("count", [2, 8])
def test_public_name_decode_preserves_source_indices_before_actual_hearing(
    monkeypatch: pytest.MonkeyPatch,
    finite: bool,
    graph: Literal["chain", "flat", "missing"],
    count: int,
) -> None:
    if finite:
        monkeypatch.setattr(DecodePipe, "capture_references", finite_references)
        monkeypatch.setattr(DecodePipe, "decode_proposals", finite_decode)
        monkeypatch.setattr(ScopePipe, "select_occurrences", finite_select)
    a, b, c = ActorId("C1"), ActorId("C2"), ActorId("C3")
    scene = Scene(
        "private location",
        "private time",
        [a, b, c, "Player"],
        {"hidden": "not context"},
        {} if graph == "flat" else {"a": ["b"], "b": ["c"], "c": []},
        {a: "a", b: "b"} if graph == "missing" else {a: "a", b: "b", c: "c"},
    )
    wire: list[JsonValue] = [None]
    expected_indices: list[int] = []
    for index in range(count):
        expected_indices.append(len(wire))
        wire.append(
            {
                "event_kind": "observation",
                "subject_id": "Caio" if index % 2 == 0 else "Narrator",
                "content": f"  C1 saw CODE-{index} — unchanged.\n ",
                "witness_ids": ["Ada", "Bruno", "Caio", "Bruno"],
            }
        )
        if index == 0:
            wire.append(
                {
                    "event_kind": "unknown",
                    "subject_id": "Ada",
                    "content": "ignored",
                    "witness_ids": [],
                }
            )
    initial = Input(wire, {a: "Ada", b: "Bruno", c: "Caio"}, scene)
    before = deepcopy(initial)
    result = decoding.run(initial)
    assert len(result) == min(count, 6)
    assert [event.source_index for event in result] == expected_indices[:6]
    for index, event in enumerate(result):
        assert event.content == f"C1 saw CODE-{index} — unchanged."
        assert event.kind == "observation"
        if index % 2:
            assert event.subject == "Narrator"
            assert event.witnesses == (a, b, c)
            assert event.proposed_witness_count == 3
        else:
            assert event.subject == c
            assert event.witnesses == ((b,) if graph == "chain" else (a, b))
            assert event.proposed_witness_count == 2
    assert initial == before
    saved = deepcopy(result)
    scene.zones.clear()
    scene.positions.clear()
    assert result == saved  # Already-scoped occurrence is not re-clamped in a later epoch.
