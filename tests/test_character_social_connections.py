"""Actual social composition; outgoing scope is not a whisper-thread repair policy."""

from copy import deepcopy
from dataclasses import replace
from typing import Literal

import pytest

from backend_logic.roles.character.context.social.contracts import (
    Input,
    Stance,
    Trust,
    View,
    Warmth,
)
from backend_logic.roles.character.context.social.pipeline import Pipe
from backend_logic.roles.character.context.social.run import run
from backend_logic.world.characters.contracts import ActorId
from backend_logic.world.characters.disposition import Disposition
from backend_logic.world.characters.perspective import PersonView
from backend_logic.world.scene.audience.contracts import Audience
from backend_logic.world.scene.contracts import Scene

A, B, C, D = (ActorId("C1"), ActorId("C2"), ActorId("C3"), ActorId("C4"))


def fixture(requested: tuple[ActorId, ...] | None = None) -> Input:
    return Input(
        A,
        {A: "Ada", B: "Bruno", C: "Clara", D: "Dario"},
        {B: PersonView(None, "the traveler", 1), C: PersonView("the guide", "guest", 2)},
        Scene(
            "PRIVATE-LOCATION",
            "PRIVATE-TIME",
            [C, B, A, "Player"],
            {"hidden": "PRIVATE-FACT"},
            {},
            {},
        ),
        {},
        requested,
    )


def labelled(initial: Input) -> Pipe:
    return Pipe.get(initial).prepare_view().perceive_others().scope_reply().project_labels()


@pytest.mark.parametrize(
    ("value", "trust", "warmth"),
    [
        (0.0, "desconfiado", "hostil"),
        (0.149999, "desconfiado", "hostil"),
        (0.15, "cauteloso", "frio"),
        (0.349999, "cauteloso", "frio"),
        (0.35, "neutro", "neutro"),
        (0.649999, "neutro", "neutro"),
        (0.65, "confiante", "caloroso"),
        (0.849999, "confiante", "caloroso"),
        (0.85, "devotado", "afetuoso"),
        (1.0, "devotado", "afetuoso"),
    ],
)
def test_both_axes_cross_exact_inclusive_source_edges(
    value: float, trust: Trust, warmth: Warmth
) -> None:
    initial = fixture()
    # Reversed registry insertion must not swap the typed axes. Baseline/gravity
    # are deliberately unsuitable for numerical admission: only value is inspected.
    initial.dyads[B] = {
        "warmth": Disposition(float("nan"), value, float("inf")),
        "trust": Disposition(-5.0, value, -10.0),
    }
    assert run(initial).view == View(
        ("the guide", "the traveler"), (Stance("the traveler", trust, warmth),), None
    )


def test_absent_empty_and_single_materialized_axes_remain_distinct() -> None:
    initial = fixture()
    assert run(initial).view.stances == ()
    initial.dyads[B] = {}
    assert run(initial).view.stances == ()
    initial.dyads[B]["trust"] = Disposition(0.5, 0.5, 0.25)
    initial.dyads[C] = {"warmth": Disposition(0.5, 0.85, 0.25)}
    assert run(initial).view.stances == (
        Stance("the guide", None, "afetuoso"),
        Stance("the traveler", "neutro", None),
    )


@pytest.mark.parametrize(
    "value", [True, False, -0.01, 1.01, float("nan"), float("inf"), -float("inf")]
)
def test_visible_scalar_admission_is_stronger_than_permissive_source_helpers(value: float) -> None:
    initial = fixture()
    initial.dyads[B] = {"trust": Disposition(0.5, value, 0.25)}
    pipe = labelled(initial)
    with pytest.raises(ValueError, match="^Invalid social disposition value$"):
        pipe.project_stances()
    assert pipe.container.stances is None and pipe.container.view is None


def test_unknown_axis_fails_only_for_selected_outgoing_dyad() -> None:
    initial = fixture()
    initial.dyads[D] = {"PRIVATE-AXIS": Disposition(0.5, float("nan"), 0.25)}
    initial.dyads[A] = {"SELF-AXIS": Disposition(0.5, float("inf"), 0.25)}
    initial.dyads[ActorId("UNREGISTERED")] = {"UNKNOWN-AXIS": Disposition(0.5, -1.0, 0.25)}
    assert run(initial).view.stances == ()
    initial.dyads[B] = {
        "trust": Disposition(0.5, 0.5, 0.25),
        "PRIVATE-AXIS": Disposition(0.5, 0.5, 0.25),
    }
    with pytest.raises(ValueError, match="^Invalid social disposition axis$"):
        run(initial)


def test_present_but_unperceivable_invalid_dyad_is_not_inspected() -> None:
    initial = fixture()
    initial.scene.zones = {"a": ["b"], "b": [], "c": ["a"]}
    initial.scene.positions = {A: "a", B: "b", C: "c"}
    initial.dyads[C] = {"PRIVATE-AXIS": Disposition(0.5, float("nan"), 0.25)}
    assert run(initial).view == View(("the traveler",), (), None)


@pytest.mark.parametrize("private", [False, True])
def test_perceivable_subjects_and_actual_hearers_use_opposite_directed_queries(
    private: bool,
) -> None:
    initial = fixture((B, C) if private else None)
    initial.scene.zones = {"a": ["b"], "b": [], "c": ["a"]}
    initial.scene.positions = {A: "a", B: "b", C: "c"}
    initial.dyads[B] = {"trust": Disposition(0.5, 0.15, 0.25)}
    output = run(initial)
    assert output.view == View(
        ("the traveler",),
        (Stance("the traveler", "cauteloso", None),),
        ("the guide",) if private else None,
    )
    assert output.audience == Audience((C,), "whisper" if private else "zone")
    # B is heard by A but cannot hear A. C hears A without being perceivable by A.
    assert B not in output.audience.recipients if output.audience.recipients else False


@pytest.mark.parametrize("missing", ["viewer", "other"])
def test_missing_placement_uses_shared_hearing_not_reader_roster_policy(
    missing: Literal["viewer", "other"],
) -> None:
    initial = fixture()
    initial.scene.zones = {"a": [], "b": [], "c": []}
    initial.scene.positions = {A: "a", B: "b", C: "c"}
    del initial.scene.positions[A if missing == "viewer" else B]
    output = run(initial)
    assert output.view.perceivable == (
        ("the guide", "the traveler") if missing == "viewer" else ("the traveler",)
    )
    assert output.audience == Audience(None if missing == "viewer" else (B,), "zone")


def test_confidants_use_cast_order_not_presence_request_or_human_first_order() -> None:
    initial = fixture((C, A, B, C))
    output = run(initial)
    assert output.audience == Audience((C, A, B, C), "whisper")
    assert output.view == View(("the guide", "the traveler"), (), ("the traveler", "the guide"))
    # Source no-zone routing preserves the requested tuple. Only the model labels
    # have cast ordering and stable label dedupe; the private audience is not rewritten.
    changed = replace(initial, canonical_names={C: "Clara", A: "Ada", B: "Bruno", D: "Dario"})
    assert run(changed).view.confidants == ("the guide", "the traveler")
    assert run(changed).audience == output.audience


def test_duplicate_labels_are_kept_for_perception_but_deduplicated_for_confidants() -> None:
    initial = fixture((C, B))
    initial.people[B] = PersonView(None, "a guest", 1)
    initial.people[C] = PersonView(None, "a guest", 2)
    initial.dyads[B] = {"trust": Disposition(0.5, 0.5, 0.25)}
    initial.dyads[C] = {"warmth": Disposition(0.5, 0.85, 0.25)}
    assert run(initial).view == View(
        ("a guest", "a guest"),
        (Stance("a guest", None, "afetuoso"), Stance("a guest", "neutro", None)),
        ("a guest",),
    )


@pytest.mark.parametrize("requested", [(), (A,)])
def test_empty_or_self_only_private_scope_never_fabricates_confidant(
    requested: tuple[ActorId, ...],
) -> None:
    initial = fixture(requested)
    assert run(initial).view.confidants == ()
    assert run(initial).audience == Audience(requested, "whisper")
    # The viewer exception permits a supplied self even when not in current presence.
    initial.scene.present_characters = [B, C, "Player"]
    assert run(initial).view.confidants == ()
    assert run(initial).audience == Audience(requested, "whisper")


def test_no_implicit_original_author_or_thread_fix_is_invented_from_cast() -> None:
    initial = fixture((C,))
    output = run(initial)
    assert output.audience == Audience((C,), "whisper")
    assert output.view.confidants == ("the guide",)
    # B may have spoken earlier, but no such provenance is an Input field. Being
    # present/perceivable is not authority to add B (or A) to this outgoing scope.
    assert output.view.perceivable == ("the guide", "the traveler")
    assert not hasattr(initial, "controlled_id") and not hasattr(initial, "original_author")


def test_private_request_clamped_to_empty_stays_private_without_ghost_confidant() -> None:
    initial = fixture((B,))
    initial.scene.zones = {"a": ["b"], "b": [], "c": []}
    initial.scene.positions = {A: "a", B: "b", C: "c"}
    output = run(initial)
    assert output.view == View(("the traveler",), (), ())
    assert output.audience == Audience((), "whisper")


def test_missing_identity_is_anonymous_and_alias_is_not_canonical_fallback() -> None:
    initial = fixture((B, C))
    initial.people.clear()
    output = run(initial)
    assert output.view == View(
        ("an unfamiliar person", "an unfamiliar person"), (), ("an unfamiliar person",)
    )
    initial.people[B] = PersonView("a childhood friend", "traveler", 1)
    assert run(initial).view.confidants == ("a childhood friend", "an unfamiliar person")
    assert "Bruno" not in run(initial).view.perceivable


def test_malformed_identity_that_reintroduces_id_fails_in_actual_child() -> None:
    initial = fixture((B,))
    initial = replace(initial, canonical_names={B: "Bruno", A: "C2", C: "Clara", D: "Dario"})
    initial.people[B] = PersonView(None, "C1", 1)
    with pytest.raises(ValueError, match="declared actor ID"):
        run(initial)


def test_prepare_detaches_only_declared_other_identity_records() -> None:
    initial = fixture((B,))
    initial.people[A] = PersonView("SELF-SECRET", "self", 1)
    initial.people[ActorId("OUTSIDE")] = PersonView("OUTSIDE-SECRET", "outsider", 1)
    before = deepcopy(initial)
    pipe = Pipe.get(initial).prepare_view()
    assert initial == before
    assert pipe.container.people == {
        B: PersonView(None, "the traveler", 1),
        C: PersonView("the guide", "guest", 2),
        D: PersonView(None, "an unfamiliar person", 0),
    }
    assert pipe.container.people[B] is not initial.people[B]
    initial.people[B].reference = "CHANGED-PRIVATE-REFERENCE"
    initial.canonical_names[B] = "CHANGED-CANONICAL-NAME"
    output = (
        pipe.perceive_others()
        .scope_reply()
        .project_labels()
        .project_stances()
        .assemble_view()
        .materialize()
    )
    assert output.view == View(("the guide", "the traveler"), (), ("the traveler",))


def test_private_scene_facts_do_not_affect_view_and_output_is_detached() -> None:
    initial = fixture((B,))
    initial.dyads[B] = {"trust": Disposition(0.5, 0.85, 0.25)}
    before = deepcopy(initial)
    output = run(initial)
    assert initial == before
    initial.scene.location = "OTHER-PRIVATE-LOCATION"
    initial.scene.time_of_day = "OTHER-PRIVATE-TIME"
    initial.scene.physical_facts["hidden"] = "NEW-PRIVATE-FACT"
    assert run(initial) == output
    initial.people[B].known_name = "different alias"
    initial.dyads[B]["trust"].value = 0.0
    initial.scene.present_characters.clear()
    assert output.view == View(
        ("the guide", "the traveler"),
        (Stance("the traveler", "devotado", None),),
        ("the traveler",),
    )
    assert output.audience == Audience((B,), "whisper")
    assert not hasattr(output.view, "audience") and not hasattr(output.view, "scene")
    assert not hasattr(output.view, "dyads") and not hasattr(output.view, "canonical_names")


@pytest.mark.parametrize(
    "recipient", [ActorId("Player"), ActorId("Narrator"), ActorId("OUTSIDE"), D]
)
def test_invalid_requested_identity_or_presence_is_rejected_before_preparation(
    recipient: ActorId,
) -> None:
    initial = fixture((recipient,))
    pipe = Pipe.get(initial)
    with pytest.raises(ValueError, match="^Invalid social view input$"):
        pipe.prepare_view()
    assert pipe.container.names is None and pipe.container.people is None


@pytest.mark.parametrize("viewer", [ActorId("Player"), ActorId("Narrator"), ActorId("OUTSIDE")])
def test_invalid_viewer_is_rejected_without_silent_public_fallback(viewer: ActorId) -> None:
    with pytest.raises(ValueError, match="^Invalid social view input$"):
        run(replace(fixture(()), viewer_id=viewer))


def test_valid_empty_midpipeline_states_are_not_missing_stages() -> None:
    initial = fixture(())
    initial.scene.present_characters = [A, "Player"]
    with pytest.raises(RuntimeError):
        Pipe().prepare_view()
    pipe = Pipe.get(initial)
    with pytest.raises(RuntimeError):
        pipe.perceive_others()
    pipe.prepare_view()
    with pytest.raises(RuntimeError):
        pipe.project_labels()
    with pytest.raises(RuntimeError):
        pipe.project_stances()
    pipe.perceive_others().scope_reply().project_labels()
    assert pipe.container.labels == {} and pipe.container.others == []
    with pytest.raises(RuntimeError):
        pipe.assemble_view()
    pipe.project_stances()
    assert pipe.container.stances == ()
    with pytest.raises(RuntimeError):
        pipe.materialize()
    assert pipe.assemble_view().materialize().view == View((), (), ())
    assert run(replace(initial, requested_audience=None)).view == View((), (), None)
