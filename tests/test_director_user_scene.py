"""D-only code-guided diagnostics, NOT new Source differential fixtures.

Branches such as non-empty scene.zones with positioned occupants, empty zone
"nobody", empty audibility "nothing outside itself", unplaced present characters
ignoring "Player", physical=None, and empty local_actors=() are code-guided
diagnostics and were not exercised in the sealed Source S13 execution. These
tests make no reachability claim.
"""

from dataclasses import replace
from typing import Literal

import pytest
from local_capture_fakes import local_state
from physical_capture_fakes import observed_physical

from backend_logic.roles.director.local.capture.contracts import CapturedActor
from backend_logic.roles.director.prompts.user.history.contracts import UserHistory
from backend_logic.roles.director.prompts.user.scene.contracts import Input
from backend_logic.roles.director.prompts.user.scene.pipeline import Pipe
from backend_logic.roles.director.prompts.user.scene.run import run
from backend_logic.roles.director.references.capture.contracts import Input as ReferenceInput
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.roles.director.references.capture.run import run as capture
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind


def fixture(
    *,
    physical_present: bool = True,
    local_actors: tuple[CapturedActor, ...] | None = None,
) -> Input:
    state = local_state("no-front")
    references = capture(ReferenceInput(state.characters, state.scene))
    history = UserHistory(["CHARACTERS PRESENT:", "", "HISTORY:", ""])
    physical = observed_physical("no-front") if physical_present else None
    return Input(
        history,
        state.characters,
        state.scene,
        references,
        physical,
        local_actors,
    )


def test_empty_zones_and_populated_physical_preserve_history_list_identity() -> None:
    state = local_state("enriched-focused-A")
    references = capture(ReferenceInput(state.characters, state.scene))
    history = UserHistory(["CHARACTERS PRESENT:", "  NAME=Synthetic Ada", "", "HISTORY:", ""])
    history_before = list(history.lines)
    physical = observed_physical("enriched-focused-A")
    initial = Input(
        history,
        state.characters,
        state.scene,
        references,
        physical,
        (CapturedActor(ActorId("C1"), "synthetic personality", "synthetic alert"),),
    )
    result = run(initial)
    assert result.lines is history.lines
    assert result.lines[: len(history_before)] == history_before
    assert result.lines[len(history_before) :] == [
        "CURRENT SCENE:",
        "  Location: Synthetic room",
        "  Time: synthetic noon",
        '  Physical facts: {"weather": "synthetic rain", "lamp": "synthetic lit"}',
        "",
        "CAPTURED PHYSICAL AUTHORITY"
        " (only these existing entity/dimension references are available):",
        '{"base_revision": 0, "base_front_revision": 0, "owner_front": "Synthetic alcove",'
        ' "catalog": [{"entity_key": "Synthetic passage", "kind": "passage",'
        ' "scene_key": "Synthetic elsewhere", "dimensions": {"aperture": "closed",'
        ' "security": "unlocked", "integrity": "intact"}}], "required_reads":'
        ' [{"entity_key": "Synthetic passage", "dimension": "aperture", "state": "closed"}],'
        ' "state_vocabularies": {"vitality": ["active", "dead", "incapacitated"],'
        ' "aperture": ["ajar", "closed", "open"], "security": ["locked", "sealed", "unlocked"],'
        ' "integrity": ["damaged", "destroyed", "intact"],'
        ' "traversability": ["clear", "obstructed"], "resource": ["ready", "spent"]}}',
        "Declare physical_proposal even for no change, with explicit empty arrays."
        " Reads and consulted_refs must name every transition source and required"
        " current-condition read. Each registration/transition must cite its exact"
        " perception_event_index: registration uses scene_change or physical_outcome;"
        " transition uses physical_outcome, never an attempt or spoken claim. New"
        " entities are explicit registrations, not inferred from prose. Registration"
        " and transition of the same entity in one resolution are invalid."
        " Program-owned provenance is not model-authored.",
        "",
        "CURRENT MOODS:",
        "  NAME=Synthetic Ada | Mood: synthetic alert",
        "",
    ]


def test_populated_zones_render_mind_names_empty_zone_audibility_and_unplaced() -> None:
    state = local_state("no-front")
    c1 = ActorId("C1")
    c2 = ActorId("C2")
    c3 = ActorId("C3")
    state.characters[c1].mind.name = "Ada Mind"
    state.characters[c1].body.name = "Ada Body Ignored"
    state.characters[c2].mind.name = "Bo Mind"
    state.characters[c2].body.name = "Bo Body Ignored"
    state.characters[c3] = Character(
        Mind("Cy Mind", "synthetic personality", [], "synthetic calm"),
        Body("Cy Body Ignored", "synthetic appearance", "synthetic cloak"),
    )
    state.scene.present_characters = [c1, c2, c3, "Player"]
    state.scene.zones = {
        "alcove": ["hall", "balcony"],
        "vault": [],
        "attic": ["alcove"],
    }
    state.scene.positions = {c1: "alcove"}
    references = capture(ReferenceInput(state.characters, state.scene))
    history = UserHistory(["HISTORY:", ""])
    history_before = list(history.lines)
    initial = Input(
        history,
        state.characters,
        state.scene,
        references,
        None,
        (),
    )
    pipe = Pipe.get(initial).render_scene()
    assert pipe.container.present_ids == (c1, c2, c3)
    assert pipe.container.lines is history.lines
    assert history.lines == [
        *history_before,
        "CURRENT SCENE:",
        "  Location: Synthetic room",
        "  Time: synthetic noon",
        '  Physical facts: {"weather": "synthetic rain", "lamp": "synthetic lit"}',
        "  Zones (audibility is one-way as listed; same zone always perceives):",
        "    alcove: hears hall, balcony | occupants: Ada Mind",
        "    vault: hears nothing outside itself | occupants: nobody",
        "    attic: hears alcove | occupants: nobody",
        "    unplaced (perceive everything): Bo Mind, Cy Mind",
        "",
    ]


def test_populated_zones_without_unplaced_characters_omits_unplaced_line() -> None:
    state = local_state("no-front")
    c1 = ActorId("C1")
    c2 = ActorId("C2")
    state.scene.present_characters = [c1, c2, "Player"]
    state.scene.zones = {"alcove": ["balcony"], "balcony": []}
    state.scene.positions = {c1: "alcove", c2: "balcony"}
    references = capture(ReferenceInput(state.characters, state.scene))
    history = UserHistory(["HISTORY:", ""])
    result = run(Input(history, state.characters, state.scene, references, None, ()))
    assert result.lines is history.lines
    assert "    unplaced (perceive everything):" not in "\n".join(result.lines)
    assert result.lines[2:8] == [
        "CURRENT SCENE:",
        "  Location: Synthetic room",
        "  Time: synthetic noon",
        '  Physical facts: {"weather": "synthetic rain", "lamp": "synthetic lit"}',
        "  Zones (audibility is one-way as listed; same zone always perceives):",
        "    alcove: hears balcony | occupants: Synthetic Ada",
    ]


def test_physical_none_omits_authority_section_and_empty_local_actors_renders_only_header() -> None:
    initial = fixture(physical_present=False, local_actors=())
    history_before = list(initial.history.lines)
    result = run(initial)
    assert result.lines is initial.history.lines
    assert "CAPTURED PHYSICAL AUTHORITY" not in "\n".join(result.lines)
    assert result.lines == [
        *history_before,
        "CURRENT SCENE:",
        "  Location: Synthetic room",
        "  Time: synthetic noon",
        '  Physical facts: {"weather": "synthetic rain", "lamp": "synthetic lit"}',
        "",
        "CURRENT MOODS:",
        "",
    ]


def test_global_vs_local_moods_use_present_cast_or_captured_actor_mood() -> None:
    state = local_state("enriched-no-front")
    c1 = ActorId("C1")
    c2 = ActorId("C2")
    assert state.scene.present_characters == [c1]
    references = capture(ReferenceInput(state.characters, state.scene))
    global_history = UserHistory(["HISTORY:", ""])
    global_result = run(
        Input(global_history, state.characters, state.scene, references, None, None)
    )
    assert global_result.lines is global_history.lines
    assert global_result.lines[-3:] == [
        "CURRENT MOODS:",
        "  NAME=Synthetic Ada | Mood: synthetic alert",
        "",
    ]

    # In local scope, actor.mood is used even if live mind.current_mood differs.
    state.characters[c2].mind.current_mood = "mutated live mood ignored in local"
    local_history = UserHistory(["HISTORY:", ""])
    local_result = run(
        Input(
            local_history,
            state.characters,
            state.scene,
            references,
            None,
            (
                CapturedActor(c2, "synthetic personality", "captured frozen mood Bo"),
                CapturedActor(c1, "synthetic personality", "captured frozen mood Ada"),
            ),
        )
    )
    assert local_result.lines is local_history.lines
    assert local_result.lines[-4:] == [
        "CURRENT MOODS:",
        "  NAME=Synthetic Bo | Mood: captured frozen mood Bo",
        "  NAME=Synthetic Ada | Mood: captured frozen mood Ada",
        "",
    ]


def test_public_lookups_occur_only_in_render_moods(monkeypatch: pytest.MonkeyPatch) -> None:
    initial = fixture(
        physical_present=True,
        local_actors=(
            CapturedActor(ActorId("C2"), "synthetic personality", "synthetic curious"),
            CapturedActor(ActorId("C1"), "synthetic personality", "synthetic alert"),
        ),
    )
    calls: list[tuple[References, str]] = []
    real_public = References.public

    def public(receiver: References, identity: str) -> str:
        calls.append((receiver, identity))
        return real_public(receiver, identity)

    monkeypatch.setattr(References, "public", public)
    pipe = Pipe.get(initial).render_scene()
    assert calls == []
    pipe.render_physical()
    assert calls == []
    pipe.render_moods()
    assert calls == [
        (initial.references, ActorId("C2")),
        (initial.references, ActorId("C1")),
    ]
    result = pipe.materialize()
    assert result.lines is initial.history.lines


@pytest.mark.parametrize("stage", ("empty", "scene", "physical", "moods"))
def test_exact_stage_guards(
    stage: Literal["empty", "scene", "physical", "moods"],
) -> None:
    pipe = Pipe.get(fixture())
    pipe.container.stage = stage
    for method in (pipe.render_physical, pipe.render_moods, pipe.materialize):
        with pytest.raises(RuntimeError):
            method()
    if stage != "empty":
        with pytest.raises(RuntimeError):
            pipe.render_scene()
    missing = Pipe()
    with pytest.raises(RuntimeError):
        missing.render_scene()


@pytest.mark.parametrize("missing", ("input", "lines", "present_ids", "detached_lines"))
@pytest.mark.parametrize("stage", ("scene", "physical"))
def test_required_intermediates_and_list_identity_guard(
    missing: Literal["input", "lines", "present_ids", "detached_lines"],
    stage: Literal["scene", "physical"],
) -> None:
    pipe = Pipe.get(fixture()).render_scene()
    if stage == "physical":
        pipe.render_physical()
    if missing == "input":
        pipe.container.input = None
    elif missing == "lines":
        pipe.container.lines = None
    elif missing == "present_ids":
        pipe.container.present_ids = None
    else:
        assert pipe.container.lines is not None
        pipe.container.lines = list(pipe.container.lines)
    with pytest.raises(RuntimeError):
        if stage == "scene":
            pipe.render_physical()
        else:
            pipe.render_moods()
    with pytest.raises(RuntimeError):
        pipe.materialize()


def test_unknown_reference_fails_without_completing() -> None:
    initial = replace(fixture(local_actors=None), references=References((), ()))
    pipe = Pipe.get(initial).render_scene().render_physical()
    with pytest.raises(ValueError, match="Unknown canonical actor reference"):
        pipe.render_moods()
    with pytest.raises(RuntimeError):
        pipe.materialize()


def test_each_completed_stage_rejects_repeat_and_partial_materialization() -> None:
    pipe = Pipe.get(fixture())
    for method in (pipe.render_scene, pipe.render_physical, pipe.render_moods):
        with pytest.raises(RuntimeError):
            pipe.materialize()
        method()
        with pytest.raises(RuntimeError):
            method()
    assert pipe.materialize().lines is pipe.container.lines
