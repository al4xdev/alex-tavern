"""Real public-name codec -> canonical scope -> directed hearing connections.

Malformed and >6 inputs are lower-boundary probes, not schema-valid full Director
responses. This slice neither appends time skips nor admits physical outcomes.
"""

from copy import deepcopy
from dataclasses import replace
from typing import Literal

import pytest

from backend_logic.roles.director.response.perceptions.contracts import Input as WireInput
from backend_logic.roles.director.response.perceptions.pipeline import Pipe as WirePipe
from backend_logic.roles.director.response.perceptions.run import run as decode
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.fronts.contracts import EventKind
from backend_logic.world.perception.scope.contracts import (
    Input as ScopeInput,
)
from backend_logic.world.perception.scope.contracts import (
    ProposedEvent,
    ScopedEvent,
    SourceIndex,
)
from backend_logic.world.perception.scope.pipeline import Pipe as ScopePipe
from backend_logic.world.perception.scope.run import run as scope
from backend_logic.world.scene.contracts import Scene

A, B, C, D = ActorId("C1"), ActorId("C2"), ActorId("C3"), ActorId("C4")


def fixture(raw: JsonValue) -> WireInput:
    return WireInput(
        raw,
        {A: "Ada", B: "Bruno", C: "Clara", D: "Dario"},
        Scene(
            "private place",
            "night",
            [C, A, B, "Player"],
            {"secret": "hidden fact"},
            {"a": [], "b": ["a"], "c": ["b"]},
            {A: "a", B: "b", C: "c"},
        ),
    )


def event(
    subject: JsonValue,
    witnesses: JsonValue,
    *,
    kind: JsonValue = "observation",
    content: JsonValue = "event",
) -> dict[str, JsonValue]:
    return {"event_kind": kind, "subject_id": subject, "content": content, "witness_ids": witnesses}


def world(proposals: tuple[ProposedEvent, ...]) -> ScopeInput:
    wire = fixture([])
    return ScopeInput(proposals, wire.scene, tuple(wire.canonical_names))


def proposed(
    index: int,
    subject: ActorId | Literal["Narrator"],
    witnesses: tuple[ActorId, ...],
    text: str = "event",
) -> ProposedEvent:
    return ProposedEvent(SourceIndex(index), "observation", subject, text, witnesses)


@pytest.mark.parametrize(
    "kind", ["observation", "audible_speech", "identity_claim", "physical_outcome", "scene_change"]
)
def test_public_names_resolve_to_ids_without_claiming_text_truth_or_normalization(
    kind: EventKind,
) -> None:
    raw: list[JsonValue] = [
        event(
            "Ada",
            ["Clara", "Bruno", "Ada", "Bruno"],
            kind=kind,
            content="  C1 — claims C2 died – not admitted.  ",
        )
    ]
    initial = fixture(raw)
    before = deepcopy(initial)
    pipe = WirePipe.get(initial).capture_references().decode_proposals()
    assert pipe.container.proposals == (
        ProposedEvent(
            SourceIndex(0), kind, A, "  C1 — claims C2 died – not admitted.  ", (C, B, A, B)
        ),
    )
    output = pipe.scope_occurrences().materialize()
    assert output == (
        ScopedEvent(SourceIndex(0), kind, A, "C1 — claims C2 died – not admitted.", (B,), 2),
    )
    assert initial == before
    assert not hasattr(output[0], "physical_changes")
    assert not hasattr(output[0], "public_reference")


@pytest.mark.parametrize("reference", ["C1", "ada", " Ada ", "the traveler", "Dario", "Unknown"])
def test_subject_requires_exact_present_public_name_not_alias_or_id(reference: str) -> None:
    with pytest.raises(ValueError):
        decode(fixture([event(reference, [])]))


def test_name_whitespace_and_case_are_preserved_not_canonicalized() -> None:
    initial = fixture([event(" Ada ", ["Bruno"])])
    initial.canonical_names[A] = " Ada "
    assert decode(initial)[0].subject == A
    with pytest.raises(ValueError):
        decode(replace(initial, raw_events=[event("Ada", [])]))
    # Unique exact names may differ only by case; no casefold collision policy.
    initial.canonical_names[D] = "bruno"
    assert decode(initial)[0].witnesses == (B,)


def test_id_shaped_public_name_still_resolves_through_name_mapping() -> None:
    initial = fixture([event("C2", ["Bruno"])])
    initial.canonical_names[A] = "C2"
    assert decode(initial)[0].subject == A  # Not B, whose storage ID happens to be C2.


@pytest.mark.parametrize("bad_name", ["", "  ", "Player", "Narrator", "Ada"])
def test_all_cast_names_even_absent_are_admitted_before_nonlist_or_empty_payload(
    bad_name: str,
) -> None:
    initial = fixture(None)
    initial.canonical_names[D] = bad_name
    before = deepcopy(initial)
    pipe = WirePipe.get(initial)
    with pytest.raises(ValueError):
        pipe.capture_references()
    assert pipe.container.names is None and pipe.container.public_to_id is None
    assert pipe.container.present is None
    assert initial == before


@pytest.mark.parametrize("reserved", ["Player", "Narrator"])
def test_reserved_cast_ids_are_not_allowed_even_with_nonreserved_public_names(
    reserved: str,
) -> None:
    initial = fixture([])
    initial.canonical_names[ActorId(reserved)] = "An otherwise unique name"
    with pytest.raises(ValueError):
        decode(initial)


@pytest.mark.parametrize("bad_place", ["presence", "position", "player-position"])
def test_capture_rejects_unknown_scene_actor_references_before_decoding(bad_place: str) -> None:
    initial = fixture([])
    if bad_place == "presence":
        initial.scene.present_characters.append(ActorId("UNKNOWN"))
    elif bad_place == "position":
        initial.scene.positions[ActorId("UNKNOWN")] = "a"
    else:
        initial.scene.positions[ActorId("Player")] = "a"
    with pytest.raises(ValueError):
        decode(initial)


def test_registered_absent_position_and_private_presence_sentinel_are_not_actor_grants() -> None:
    initial = fixture([event("Ada", ["Bruno"])])
    initial.scene.positions[D] = "a"
    assert decode(initial)[0].witnesses == (B,)
    with pytest.raises(ValueError):
        decode(replace(initial, raw_events=[event("Ada", ["Dario"])]))


@pytest.mark.parametrize("bad_reference", [None, 3, True, ["Ada"], {"actor": "Ada"}, "Unknown"])
@pytest.mark.parametrize("field", ["subject", "witness"])
def test_every_present_reference_is_checked_even_in_blank_invalid_kind_rows(
    bad_reference: JsonValue, field: Literal["subject", "witness"]
) -> None:
    raw = event(
        bad_reference if field == "subject" else "Ada",
        [bad_reference] if field == "witness" else [],
        kind="unknown-kind",
        content=" ",
    )
    with pytest.raises(ValueError):
        decode(fixture([raw]))


@pytest.mark.parametrize(
    "malformed", ["missing-subject", "missing-content", "nonlist-witnesses", "missing-kind"]
)
def test_structural_drop_does_not_hide_other_present_bad_reference(malformed: str) -> None:
    row = event("Ada", ["Unknown"])
    if malformed == "missing-subject":
        del row["subject_id"]
    elif malformed == "missing-content":
        del row["content"]
    elif malformed == "missing-kind":
        del row["event_kind"]
    else:
        row["subject_id"] = "Unknown"
        row["witness_ids"] = "not a list"
    with pytest.raises(ValueError):
        decode(fixture([row]))


def test_reference_validation_continues_after_six_accepted_events() -> None:
    rows: list[JsonValue] = [event("Ada", []) for _ in range(6)]
    rows.append(event("Ada", ["Unknown"], kind="malformed", content=" "))
    with pytest.raises(ValueError):
        decode(fixture(rows))


def test_narrator_is_environmental_subject_not_public_witness() -> None:
    initial = fixture([event("Narrator", ["Clara", "Ada", "Clara"])])
    assert decode(initial) == (
        ScopedEvent(SourceIndex(0), "observation", "Narrator", "event", (C, A), 2),
    )
    with pytest.raises(ValueError):
        decode(fixture([event("Ada", ["Narrator"])]))


@pytest.mark.parametrize("raw", [None, False, 7, "text", {"subject_id": "Unknown"}])
def test_nonlist_foreign_event_field_is_empty_not_an_object_to_decode(raw: JsonValue) -> None:
    assert decode(fixture(raw)) == ()


def test_nonobjects_and_structurally_incomplete_valid_reference_rows_are_dropped() -> None:
    rows: list[JsonValue] = [
        None,
        42,
        True,
        [],
        "text",
        {},
        {"subject_id": "Ada"},
        {"witness_ids": ["Bruno"]},
        event("Ada", None),
        event("Ada", [], kind=5),
        event("Ada", [], content=False),
        event("Ada", [], kind="unknown-kind"),
        event("Ada", [], content=" "),
        event("Ada", [], content=" accepted "),
    ]
    assert decode(fixture(rows)) == (
        ScopedEvent(SourceIndex(13), "observation", A, "accepted", (), 0),
    )


def test_first_six_accepted_positions_are_not_first_six_wire_rows_or_renumbered() -> None:
    rows: list[JsonValue] = [
        None,
        event("Ada", [], content=" "),
        event("Ada", [], content="same"),
        event("Ada", [], kind="ignored-kind"),
    ]
    rows.extend(event("Ada", [], content="same") for _ in range(6))
    result = decode(fixture(rows))
    assert result == tuple(
        ScopedEvent(SourceIndex(index), "observation", A, "same", (), 0)
        for index in (2, 4, 5, 6, 7, 8)
    )
    # Empty witnesses consume slots; equal content is not occurrence deduplication.
    assert len(result) == 6


def test_canonical_unknown_reserved_or_absent_subjects_do_not_consume_slots() -> None:
    ghost = ActorId("UNKNOWN")
    proposals = (
        proposed(0, ghost, ()),
        proposed(1, ActorId("Player"), ()),
        proposed(2, D, ()),
        proposed(3, A, (), " \t"),
        *(proposed(index, A, (), "same") for index in range(4, 11)),
    )
    initial = world(proposals)
    # Direct canonical malformed-presence probe: the stronger world selector must
    # not admit the unknown actor merely because presence names it.
    initial.scene.present_characters.append(ghost)
    result = scope(initial)
    assert tuple(item.source_index for item in result) == (4, 5, 6, 7, 8, 9)
    assert all(item.witnesses == () and item.proposed_witness_count == 0 for item in result)


def test_distinct_proposed_reference_count_precedes_filtering_and_excludes_subject() -> None:
    ghost = ActorId("UNKNOWN")
    initial = world(
        (proposed(0, A, (C, B, C, A, ghost, ActorId("Player"), ActorId("Narrator"), D)),)
    )
    assert scope(initial) == (ScopedEvent(SourceIndex(0), "observation", A, "event", (B,), 6),)


@pytest.mark.parametrize(
    "profile",
    ["reverse", "transitive", "direct", "no-graph", "unplaced-subject", "unplaced-witness"],
)
def test_directed_hearing_is_not_reversed_or_transitively_expanded(profile: str) -> None:
    initial = world((proposed(0, A, (C, B, A, B)),))
    if profile == "reverse":
        initial.scene.zones = {"a": ["b"], "b": [], "c": []}
        expected: tuple[ActorId, ...] = ()
    elif profile == "transitive":
        expected = (B,)
    elif profile == "direct":
        initial.scene.zones["c"] = ["a"]
        expected = (C, B)
    elif profile == "no-graph":
        initial.scene.zones = {}
        expected = (C, B)
    elif profile == "unplaced-subject":
        del initial.scene.positions[A]
        expected = (C, B)
    else:
        del initial.scene.positions[C]
        expected = (C, B)
    assert scope(initial) == (ScopedEvent(SourceIndex(0), "observation", A, "event", expected, 2),)


def test_environmental_upper_bound_does_not_invent_witnesses_or_apply_actor_hearing() -> None:
    initial = world((proposed(0, "Narrator", (C, A, C)), proposed(1, "Narrator", ())))
    initial.scene.zones = {"a": [], "b": [], "c": []}
    assert scope(initial) == (
        ScopedEvent(SourceIndex(0), "observation", "Narrator", "event", (C, A), 2),
        ScopedEvent(SourceIndex(1), "observation", "Narrator", "event", (), 0),
    )


@pytest.mark.parametrize(
    "indices",
    [
        (True,),
        (False,),
        (-1,),
        (0, 0),
        (2, 1),
        (0, 1, 2, 3, 4, 5, 5),
        (0, 1, 2, 3, 4, 5, -1),
        (0, 1, 2, 3, 4, 5, True),
    ],
)
def test_invalid_canonical_indices_fail_across_all_proposals_even_beyond_cap(
    indices: tuple[int, ...],
) -> None:
    initial = world(tuple(proposed(index, A, ()) for index in indices))
    pipe = ScopePipe.get(initial)
    with pytest.raises(ValueError):
        pipe.select_occurrences()
    assert pipe.container.selected is None and pipe.container.scoped is None


def test_names_and_proposals_are_detached_and_scene_changes_do_not_reclamp_results() -> None:
    raw_row = event("Ada", ["Bruno"], content=" claim — C2 ")
    initial = fixture([raw_row])
    before = deepcopy(initial)
    pipe = WirePipe.get(initial).capture_references()
    assert initial == before
    initial.canonical_names[A] = "Renamed after capture"
    pipe.decode_proposals()
    raw_row["content"] = "MUTATED RAW CONTENT"
    raw_row["witness_ids"] = []
    result = pipe.scope_occurrences().materialize()
    assert result == (ScopedEvent(SourceIndex(0), "observation", A, "claim — C2", (B,), 1),)
    initial.scene.zones["b"] = []
    initial.scene.present_characters.remove(B)
    initial.scene.physical_facts["secret"] = "OTHER PRIVATE FACT"
    assert pipe.materialize() == result
    assert result[0].witnesses == (B,)
    # This result describes the original scoping epoch; it is not current hearing
    # or authorization to serialize its canonical IDs into Character context.


def test_world_selection_does_not_mutate_proposal_text_or_alias_selected_record() -> None:
    original = proposed(4, A, (B,), "  C1 — private claim  ")
    initial = world((original,))
    before = deepcopy(initial)
    pipe = ScopePipe.get(initial).select_occurrences()
    assert pipe.container.selected == [proposed(4, A, (B,), "C1 — private claim")]
    assert pipe.container.selected[0] is not original
    assert pipe.scope_witnesses().materialize()[0].content == "C1 — private claim"
    assert initial == before


def test_empty_cast_valid_empty_stages_and_missing_stage_guards() -> None:
    initial = WireInput([], {}, Scene("empty", "night", ["Player"], {}, {}, {}))
    assert decode(initial) == ()
    with pytest.raises(RuntimeError):
        WirePipe().capture_references()
    pipe = WirePipe.get(initial)
    with pytest.raises(RuntimeError):
        pipe.decode_proposals()
    pipe.capture_references()
    with pytest.raises(RuntimeError):
        pipe.scope_occurrences()
    pipe.decode_proposals()
    with pytest.raises(RuntimeError):
        pipe.materialize()
    assert pipe.scope_occurrences().materialize() == ()
    with pytest.raises(RuntimeError):
        ScopePipe().select_occurrences()
    world_pipe = ScopePipe.get(ScopeInput((), initial.scene, ()))
    with pytest.raises(RuntimeError):
        world_pipe.scope_witnesses()
    world_pipe.select_occurrences()
    with pytest.raises(RuntimeError):
        world_pipe.materialize()
    assert world_pipe.scope_witnesses().materialize() == ()
