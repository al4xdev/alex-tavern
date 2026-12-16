"""Real record runs against source-derived audience and collection cases.

Runner1718–1739/4330–4359 and perception26–51 are read-only references,
not imports. Resolved fixtures exercise this local prevalidated stage, not
canonical-state admission or the still-separate reader/model projection.
Schema34 deliberately stores the submitting actor rather than source's Player;
later control edits must not reattribute old texts (session-schema.md).
"""

from copy import deepcopy
from dataclasses import replace
from typing import Literal

import pytest
from session_state_fakes import case
from test_turn_input_connections import Observer, Transform

from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.history import HistoryRecord
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.input.contracts import (
    InputTexts,
    MoveField,
    ResolvedInput,
    Routing,
    Submission,
)
from backend_logic.sessions.turn.input.records import run as recording
from backend_logic.sessions.turn.input.records.contracts import Input
from backend_logic.sessions.turn.input.records.pipeline import Pipe
from backend_logic.sessions.turn.input.resolve import run as resolving
from backend_logic.sessions.turn.input.resolve.contracts import Input as ResolveInput
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind


def scene_state() -> SessionState:
    state = case("records", 7, "private memory").state
    for number in range(2, 8):
        actor = ActorId(f"C{number}")
        state.characters[actor] = Character(
            Mind(f"Actor {number}", "careful", [], "calm"),
            Body(f"Actor {number}", "traveler", "coat"),
        )
    # C7 is known but absent; unknown and Player are not witnesses.
    state.scene.present_characters = [
        ActorId("C6"),
        ActorId("C5"),
        ActorId("C4"),
        ActorId("C3"),
        ActorId("C2"),
        ActorId("C1"),
        ActorId("unknown"),
        "Player",
    ]
    state.scene.zones = {
        "subject": ["reverse"],
        "direct": ["subject"],
        "reverse": [],
        "transitive": ["direct"],
    }
    state.scene.positions = {
        ActorId("C1"): "subject",
        ActorId("C2"): "direct",
        ActorId("C3"): "reverse",
        ActorId("C4"): "transitive",
        ActorId("C5"): "subject",
        ActorId("C7"): "direct",
    }
    return state


def resolved(
    audience: tuple[ActorId, ...] | None = None,
    *,
    texts: InputTexts | None = None,
    skip: bool = False,
    transformed: tuple[MoveField, ...] = (),
) -> ResolvedInput:
    return ResolvedInput(
        InputTexts("hello", "", "look", "wind") if texts is None else texts,
        Routing(None, skip, audience),
        None,
        None,
        transformed,
    )


def test_directed_edge_not_transpose_or_transitive_and_only_present_known_actors() -> None:
    state = scene_state()
    unchanged = deepcopy(state)
    rows = recording.run(Input(state, resolved()))
    eligible = [ActorId("C2"), ActorId("C5"), ActorId("C6")]
    assert rows == [
        HistoryRecord(ActorId("C1"), "hello", "speech", False, eligible, "zone"),
        HistoryRecord(ActorId("C1"), "look", "action", False, eligible, "zone"),
    ]
    assert state == unchanged
    # Public scope ignores absent/unknown/sentinel occupants, rather than making
    # those occupants a reason to force a private list when all real others hear.
    state.scene.positions[ActorId("C3")] = "subject"
    state.scene.positions[ActorId("C4")] = "subject"
    assert all(row.audience is None for row in recording.run(Input(state, resolved())))


@pytest.mark.parametrize("placement", ["author-unplaced", "witnesses-unplaced", "same-zone"])
def test_shared_space_and_missing_placements_keep_public_none(
    placement: Literal["author-unplaced", "witnesses-unplaced", "same-zone"],
) -> None:
    state = scene_state()
    if placement == "author-unplaced":
        del state.scene.positions[ActorId("C1")]
    elif placement == "witnesses-unplaced":
        state.scene.positions = {ActorId("C1"): "subject"}
    else:
        state.scene.positions = dict.fromkeys(state.characters, "subject")
    rows = recording.run(Input(state, resolved()))
    assert [row.audience for row in rows] == [None, None]
    assert [row.audience_origin for row in rows] == ["zone", "zone"]


@pytest.mark.parametrize("zones", [False, True])
def test_whisper_order_without_zones_and_sorted_clamping_with_zones(zones: bool) -> None:
    state = scene_state()
    supplied = (ActorId("C6"), ActorId("C3"), ActorId("C2"), ActorId("C1"))
    if not zones:
        state.scene.zones.clear()
    rows = recording.run(Input(state, resolved(supplied)))
    expected = [ActorId("C1"), ActorId("C2"), ActorId("C6")] if zones else list(supplied)
    assert [row.audience for row in rows] == [expected, expected]
    assert [row.audience_origin for row in rows] == ["whisper", "whisper"]
    assert supplied == (ActorId("C6"), ActorId("C3"), ActorId("C2"), ActorId("C1"))


def test_no_zones_keeps_public_none_despite_disconnected_positions() -> None:
    state = scene_state()
    state.scene.zones.clear()
    assert all(row.audience is None for row in recording.run(Input(state, resolved())))


@pytest.mark.parametrize("whisper", [False, True])
def test_empty_clamp_is_not_public_none(whisper: bool) -> None:
    state = scene_state()
    state.scene.positions = {
        actor: "subject" if actor == ActorId("C1") else "reverse" for actor in state.characters
    }
    move = resolved((ActorId("C3"),) if whisper else None)
    rows = recording.run(Input(state, move))
    assert [row.audience for row in rows] == [[], []]
    assert [row.audience_origin for row in rows] == [
        "whisper" if whisper else "zone",
        "whisper" if whisper else "zone",
    ]


def test_author_whisper_is_retained_without_adding_other_eligible_witnesses() -> None:
    state = scene_state()
    rows = recording.run(Input(state, resolved((ActorId("C1"),))))
    assert [row.audience for row in rows] == [[ActorId("C1")], [ActorId("C1")]]
    assert all(row.audience_origin == "whisper" for row in rows)


@pytest.mark.parametrize(
    "transformed", [(), ("speech",), ("thought",), ("action",), ("speech", "thought", "action")]
)
def test_order_truthy_whitespace_thought_metadata_and_each_transformed_flag(
    transformed: tuple[MoveField, ...],
) -> None:
    state = scene_state()
    move = resolved(
        (ActorId("C2"),),
        texts=InputTexts(" hello ", " secret ", " \t", "event is not a row"),
        transformed=transformed,
    )
    rows = recording.run(Input(state, move))
    assert rows == [
        HistoryRecord(
            ActorId("C1"), " hello ", "speech", "speech" in transformed, [ActorId("C2")], "whisper"
        ),
        HistoryRecord(ActorId("C1"), " secret ", "thought", "thought" in transformed, None, "zone"),
        HistoryRecord(
            ActorId("C1"), " \t", "action", "action" in transformed, [ActorId("C2")], "whisper"
        ),
    ]
    # These canonical metadata are not publication permission for thought.
    assert not hasattr(rows[1], "scene_snapshot")
    assert state.history.current_turn_number == 1


@pytest.mark.parametrize(
    "texts,skip,kinds",
    [
        (InputTexts("", "", "", "wind"), False, ()),
        (InputTexts(" ", "", "\t", "wind"), True, ()),
        (InputTexts("", "private", "", ""), False, ("thought",)),
        (InputTexts("", "", "look", ""), False, ("action",)),
        (InputTexts("hi", "", "", ""), False, ("speech",)),
    ],
)
def test_skip_event_only_and_empty_fields(
    texts: InputTexts,
    skip: bool,
    kinds: tuple[MoveField, ...],
) -> None:
    state = scene_state()
    # Coherent prevalidation: skip whitespace is legal, but skip meaningful
    # speech/thought/action never reaches this leaf from input.resolve.
    checking.run(Submission(texts, None, skip, None, None))
    rows = recording.run(Input(state, resolved(texts=texts, skip=skip)))
    assert tuple(row.content_type for row in rows) == kinds


def test_audience_lists_are_independent_across_rows_runs_and_canonical_state() -> None:
    state = scene_state()
    unchanged = deepcopy(state)
    move = resolved((ActorId("C6"), ActorId("C2")))
    rows = recording.run(Input(state, move))
    second = recording.run(Input(state, move))
    speech, action = rows
    assert speech.audience is not None and action.audience is not None
    assert speech.audience is not action.audience
    speech.audience.clear()
    assert action.audience == [ActorId("C2"), ActorId("C6")]
    assert second[0].audience == [ActorId("C2"), ActorId("C6")]
    action.audience.append(ActorId("C1"))
    rows.clear()
    assert move.routing.audience == (ActorId("C6"), ActorId("C2"))
    assert state == unchanged
    assert len(second) == 2


@pytest.mark.parametrize("zones", [False, True])
async def test_real_check_resolve_to_records_preserves_filtered_text_and_routing(
    zones: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = scene_state()
    if not zones:
        state.scene.zones.clear()
    unchanged = deepcopy(state)
    submission = Submission(
        InputTexts("hello", "secret", " ", "wind"),
        "Narrator",
        False,
        ("C6", "C3", "C2", "C1", "C2"),
        None,
    )
    sequence: list[str] = []
    locks = LockRegistry()
    observer = Observer(sequence)
    Transform(sequence, locks, state.session_id).install(monkeypatch)
    async with locks.session(state.session_id):
        move = await resolving.run(
            ResolveInput(state, 2, checking.run(submission)),
            observer=observer,
        )
        rows = recording.run(Input(state, move))
    expected = (
        [ActorId("C1"), ActorId("C2"), ActorId("C6")]
        if zones
        else [ActorId("C6"), ActorId("C3"), ActorId("C2"), ActorId("C1")]
    )
    assert rows == [
        HistoryRecord(ActorId("C1"), "HELLO", "speech", True, expected, "whisper"),
        HistoryRecord(ActorId("C1"), "secret", "thought", False, None, "zone"),
        HistoryRecord(ActorId("C1"), " ", "action", False, expected, "whisper"),
    ]
    assert move.effective_force_speaker == "Narrator"
    assert move.texts.event == "WIND" and move.transformed_fields == ("speech",)
    assert sequence == ["raw", "transform", "effective"]
    assert observer.effective_entries[0].texts == move.texts
    assert state == unchanged


def test_incomplete_pipeline_stages_fail_explicitly() -> None:
    with pytest.raises(RuntimeError, match="resolved input"):
        Pipe().scope_audience()
    with pytest.raises(RuntimeError, match="scoped audience"):
        Pipe.get(Input(scene_state(), resolved())).collect()
    with pytest.raises(RuntimeError, match="not completed"):
        Pipe().materialize()


def test_no_other_present_actor_leaves_public_scope_none() -> None:
    state = scene_state()
    state.scene.present_characters = [ActorId("C1"), "Player"]
    rows = recording.run(Input(state, replace(resolved(), texts=InputTexts("hi", "", "", ""))))
    assert rows == [HistoryRecord(ActorId("C1"), "hi", "speech", False, None, "zone")]
