"""Actual run rehearsals with typed fakes, not name/scope-rule verification."""

from copy import deepcopy

import pytest

from backend_logic.roles.director.planning.decisions.capture import run as capturing
from backend_logic.roles.director.planning.decisions.capture.contracts import DecisionContext
from backend_logic.roles.director.planning.decisions.capture.contracts import Input as CaptureInput
from backend_logic.roles.director.planning.decisions.capture.pipeline import Pipe as CapturePipe
from backend_logic.roles.director.references.capture import run as references
from backend_logic.roles.director.references.capture.contracts import Input, References
from backend_logic.roles.director.references.capture.pipeline import Pipe
from backend_logic.world.characters.contracts import ActorId, Body, Character, Mind
from backend_logic.world.fronts.contracts import FrontState
from backend_logic.world.physical.contracts import DurableState
from backend_logic.world.scene.contracts import Scene


def fixture() -> Input:
    return Input(
        {
            ActorId("C1"): Character(Mind(" Ada ", "careful", [], "calm"), Body("Body A", "", "")),
            ActorId("C2"): Character(Mind("Bo", "careful", [], "calm"), Body("Body B", "", "")),
        },
        Scene("Room", "noon", [ActorId("C1"), "Player"], {}, {}, {}),
    )


@pytest.mark.parametrize("reject_scene", (False, True))
def test_real_reference_run_handoffs_and_scene_failure(
    monkeypatch: pytest.MonkeyPatch, reject_scene: bool
) -> None:
    initial = fixture()
    before = deepcopy(initial)
    calls: list[str] = []
    instances: list[Pipe] = []

    def names(pipe: Pipe) -> Pipe:
        assert pipe.container.input is initial
        calls.append("names")
        instances.append(pipe)
        pipe.container.by_name = {" Ada ": ActorId("C1"), "Bo": ActorId("C2")}
        pipe.container.by_id = {ActorId("C1"): " Ada ", ActorId("C2"): "Bo"}
        pipe.container.names_checked = True
        return pipe

    def present(pipe: Pipe) -> Pipe:
        assert pipe is instances[0]
        assert pipe.container.names_checked
        assert pipe.container.by_id[ActorId("C1")] == " Ada "
        calls.append("present")
        pipe.container.present = (ActorId("C1"),)
        pipe.container.presence_selected = True
        return pipe

    def scene(pipe: Pipe) -> Pipe:
        assert pipe is instances[0]
        assert pipe.container.presence_selected
        assert pipe.container.present == (ActorId("C1"),)
        calls.append("scene")
        if reject_scene:
            raise ValueError("synthetic scene rejection")
        pipe.container.scene_checked = True
        return pipe

    monkeypatch.setattr(Pipe, "capture_names", names)
    monkeypatch.setattr(Pipe, "select_present", present)
    monkeypatch.setattr(Pipe, "validate_scene", scene)
    if reject_scene:
        with pytest.raises(ValueError, match="synthetic scene rejection"):
            references.run(initial)
        with pytest.raises(RuntimeError, match="has not completed"):
            instances[0].materialize()
    else:
        result = references.run(initial)
        assert result.actors == ((ActorId("C1"), " Ada "), (ActorId("C2"), "Bo"))
        assert result.present == (ActorId("C1"),)
        instances[0].container.by_id.clear()
        assert len(result.actors) == 2
    assert calls == ["names", "present", "scene"]
    assert initial == before


@pytest.mark.parametrize("reject_references", (False, True))
def test_real_capture_passes_same_characters_scene_and_reference_return(
    monkeypatch: pytest.MonkeyPatch, reject_references: bool
) -> None:
    supplied = fixture()
    initial = CaptureInput(
        7,
        supplied.characters,
        supplied.scene,
        FrontState(2, [], [], [], None),
        DurableState(),
        None,
    )
    before = deepcopy(initial)
    returned = References(((ActorId("C1"), " Ada "), (ActorId("C2"), "Bo")), (ActorId("C1"),))
    calls: list[str] = []
    contexts: list[DecisionContext] = []

    def capture_names(candidate: Input) -> References:
        assert candidate.characters is initial.characters
        assert candidate.scene is initial.scene
        calls.append("references")
        if reject_references:
            raise ValueError("synthetic reference rejection")
        return returned

    def scope(pipe: CapturePipe) -> CapturePipe:
        assert pipe.container.input is initial
        assert pipe.container.graph_checked
        assert pipe.container.references is returned
        calls.append("scope")
        context = DecisionContext(7, 2, None, None, (returned.actors[0],), (), ())
        contexts.append(context)
        pipe.container.context = context
        return pipe

    monkeypatch.setattr(references, "run", capture_names)
    monkeypatch.setattr(CapturePipe, "capture_scope", scope)
    if reject_references:
        with pytest.raises(ValueError, match="synthetic reference rejection"):
            capturing.run(initial)
        assert calls == ["references"]
        assert not contexts
    else:
        result = capturing.run(initial)
        assert result is contexts[0]
        assert result.actors == ((ActorId("C1"), " Ada "),)
        assert calls == ["references", "scope"]
    assert initial == before
