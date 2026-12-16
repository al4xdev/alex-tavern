"""D-only source-code-guided diagnostics, NOT new Source differential fixtures.

Absent-local, empty cast/local scope and summary variants were not exercised
in the sealed Source S11 execution. These tests make no reachability claim.
"""

from copy import deepcopy
from dataclasses import replace
from typing import Literal

import pytest
from local_capture_fakes import local_state

from backend_logic.roles.director.local.capture.contracts import CapturedActor
from backend_logic.roles.director.prompts.user.prefix.contracts import Input
from backend_logic.roles.director.prompts.user.prefix.pipeline import Pipe
from backend_logic.roles.director.prompts.user.prefix.run import run
from backend_logic.roles.director.references.capture.contracts import Input as ReferenceInput
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.roles.director.references.capture.run import run as capture
from backend_logic.world.characters.contracts import ActorId


def fixture(*, local: bool = True, absent: bool = False, summary: str = "") -> Input:
    state = local_state("no-front")
    for character in state.characters.values():
        character.mind.personality = "current mind personality"
        character.mind.current_mood = "private current mood"
        character.body.name = "NOT THE PUBLIC NAME"
    if absent:
        state.scene.present_characters = ["Player"]
        state.scene.positions = {}
    references = capture(ReferenceInput(state.characters, state.scene))
    return Input(
        state.characters,
        state.scene,
        references,
        (CapturedActor(ActorId("C1"), "captured personality", "private captured mood"),)
        if local
        else None,
        summary,
    )


@pytest.mark.parametrize("absent", (False, True))
def test_local_profiles_use_captured_personality_and_public_names(absent: bool) -> None:
    initial = fixture(absent=absent)
    before = deepcopy(initial)
    pipe = Pipe.get(initial).select_characters()
    assert initial.local_actors is not None and pipe.container.local_actor_map is not None
    assert pipe.container.local_actor_map[ActorId("C1")] is initial.local_actors[0]
    lines = pipe.container.lines
    result = pipe.render_present().render_absent().render_summary().materialize()
    assert result.lines is lines
    assert "    Personality: captured personality" in result.lines
    assert "    Role: local front participant" in result.lines
    assert (
        "    Role: external actor, identity only"
        if absent
        else "    Role: external actor, public physical/spatial context only"
    ) in result.lines
    assert [line for line in result.lines if line.startswith("  NAME=")] == [
        "  NAME=Synthetic Ada",
        "  NAME=Synthetic Bo",
    ]
    text = "\n".join(result.lines)
    for forbidden in (
        "current mind personality",
        "private current mood",
        "private captured mood",
        "NOT THE PUBLIC NAME",
        "C1",
        "C2",
        "Player",
        "control",
        "HISTORY:",
    ):
        assert forbidden not in text
    if absent:
        assert "Appearance:" not in text and "Outfit:" not in text
    else:
        assert "    Appearance: synthetic appearance" in result.lines
        assert "    Outfit: synthetic blue coat" in result.lines
    assert initial == before


@pytest.mark.parametrize("local", (False, True))
@pytest.mark.parametrize("summary", ("", " \t\n", "public summary", " \tpublic summary \n"))
def test_empty_cast_summary_and_scope(local: bool, summary: str) -> None:
    seed = fixture(local=local, summary=summary)
    scene = replace(seed.scene, present_characters=["Player"], positions={})
    references = capture(ReferenceInput({}, scene))
    initial = replace(
        seed, characters={}, scene=scene, references=references, local_actors=() if local else None
    )
    before = deepcopy(initial)
    expected = ["CHARACTERS PRESENT:", ""]
    if summary.strip():
        expected += [
            "SHARED PUBLIC COMPACT WORLD HISTORY:" if local else "STORY SO FAR:",
            "  public summary",
            "",
        ]
    first, second = run(initial), run(initial)
    assert first.lines == second.lines == expected
    assert first.lines is not second.lines and initial == before


def test_empty_local_tuple_is_not_global() -> None:
    initial = fixture()
    local = run(replace(initial, local_actors=()))
    global_prefix = run(replace(initial, local_actors=None))
    assert sum("Personality:" in line for line in local.lines) == 0
    assert sum("public physical/spatial context only" in line for line in local.lines) == 2
    assert sum("Personality: current mind personality" in line for line in global_prefix.lines) == 2


def test_cast_order_not_scene_order_and_global_absent_identity_only() -> None:
    initial = fixture(local=False)
    initial.scene.present_characters = [ActorId("C2"), ActorId("C1"), "Player"]
    pipe = Pipe.get(initial).select_characters()
    assert pipe.container.present_ids == (ActorId("C1"), ActorId("C2"))
    assert pipe.container.absent_ids == () and pipe.container.local_actor_map is None
    absent = run(fixture(local=False, absent=True))
    assert absent.lines == [
        "CHARACTERS PRESENT:",
        "",
        "CHARACTERS ELSEWHERE (not in the current scene):",
        "  NAME=Synthetic Ada",
        "  NAME=Synthetic Bo",
        "",
    ]


@pytest.mark.parametrize("stage", ("empty", "selected", "present", "absent", "summary"))
def test_exact_stage_guards(
    stage: Literal["empty", "selected", "present", "absent", "summary"],
) -> None:
    pipe = Pipe.get(fixture())
    pipe.container.stage = stage
    # Even a plausible stage cannot replace required intermediate data.
    for method in (pipe.render_present, pipe.render_absent, pipe.render_summary, pipe.materialize):
        with pytest.raises(RuntimeError):
            method()
    if stage != "empty":
        with pytest.raises(RuntimeError):
            pipe.select_characters()
    missing = Pipe()
    with pytest.raises(RuntimeError):
        missing.select_characters()


@pytest.mark.parametrize(
    "missing", ("input", "lines", "present_ids", "absent_ids", "local_actor_map")
)
@pytest.mark.parametrize("stage", ("selected", "present", "absent"))
def test_required_intermediates(
    missing: Literal["input", "lines", "present_ids", "absent_ids", "local_actor_map"],
    stage: Literal["selected", "present", "absent"],
) -> None:
    pipe = Pipe.get(fixture()).select_characters()
    if stage in {"present", "absent"}:
        pipe.render_present()
    if stage == "absent":
        pipe.render_absent()
    if missing == "input":
        pipe.container.input = None
    elif missing == "lines":
        pipe.container.lines = None
    elif missing == "present_ids":
        pipe.container.present_ids = None
    elif missing == "absent_ids":
        pipe.container.absent_ids = None
    else:
        pipe.container.local_actor_map = None
    with pytest.raises(RuntimeError):
        if stage == "selected":
            pipe.render_present()
        elif stage == "present":
            pipe.render_absent()
        else:
            pipe.render_summary()
    with pytest.raises(RuntimeError):
        pipe.materialize()


@pytest.mark.parametrize("absent", (False, True))
def test_reference_error_propagates_without_materializing(absent: bool) -> None:
    initial = replace(fixture(absent=absent), references=References((), ()))
    pipe = Pipe.get(initial).select_characters()
    with pytest.raises(ValueError, match="Unknown canonical actor reference"):
        pipe.render_present().render_absent()
    with pytest.raises(RuntimeError):
        pipe.materialize()


def test_public_lookups_happen_once_in_corresponding_section(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    initial = fixture(local=False)
    initial.scene.present_characters = [ActorId("C1"), "Player"]
    initial.scene.positions = {
        identity: position
        for identity, position in initial.scene.positions.items()
        if identity == ActorId("C1")
    }
    initial = replace(
        initial, references=capture(ReferenceInput(initial.characters, initial.scene))
    )
    before = deepcopy(initial)
    calls: list[tuple[References, str]] = []
    real_public = References.public

    def public(receiver: References, identity: str) -> str:
        calls.append((receiver, identity))
        return real_public(receiver, identity)

    monkeypatch.setattr(References, "public", public)
    pipe = Pipe.get(initial).select_characters()
    assert calls == []
    assert pipe.container.present_ids == (ActorId("C1"),)
    assert pipe.container.absent_ids == (ActorId("C2"),)
    lines = pipe.container.lines
    pipe.render_present()
    assert calls == [(initial.references, ActorId("C1"))]
    pipe.render_absent()
    assert calls == [(initial.references, ActorId("C1")), (initial.references, ActorId("C2"))]
    result = pipe.render_summary().materialize()
    assert len(calls) == 2 and all(receiver is initial.references for receiver, _ in calls)
    assert result.lines is lines and initial == before


def test_each_completed_stage_rejects_repeat_and_partial_materialization() -> None:
    pipe = Pipe.get(fixture())
    for method in (
        pipe.select_characters,
        pipe.render_present,
        pipe.render_absent,
        pipe.render_summary,
    ):
        with pytest.raises(RuntimeError):
            pipe.materialize()
        method()
        with pytest.raises(RuntimeError):
            method()
    assert pipe.materialize().lines is pipe.container.lines
