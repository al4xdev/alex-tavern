"""System-only privacy: real focus changes, public roster/text do not reveal control."""

from copy import deepcopy

import pytest
from local_capture_fakes import local_state
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.prompts.system import run as rendering
from backend_logic.roles.director.prompts.system.contracts import Input as RoleInput
from backend_logic.sessions.compaction.automatic.probe.system import run as probing
from backend_logic.sessions.state.contracts import ControlOwnership
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId


async def test_control_changes_focus_not_system_input_or_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inputs: list[RoleInput] = []
    texts: list[str] = []
    real_render = rendering.run

    def render(candidate: RoleInput) -> str:
        inputs.append(candidate)
        return real_render(candidate)

    monkeypatch.setattr(rendering, "run", render)
    for actor, front in ((ActorId("C1"), "frontA"), (ActorId("C2"), "frontB")):
        state = local_state("populated-control")
        state.control = ControlOwnership(actor)
        state.narrator_directives = ""
        state.scene.present_characters.reverse()
        for character in state.characters.values():
            character.body.name = "Body name is not the public identity"
        before = deepcopy(state)
        locks = LockRegistry()
        lock = locks.session(state.session_id)
        trace: list[str] = []
        async with lock:
            prepared = await preparing.run(
                PrepareInput(state, checking.run(submission("populated-control"))),
                input_filter=PassThrough(locks, trace),
                observer=Observer(locks, trace),
                new_operation_id=lambda: "synthetic-system-control",
            )
            draft = drafting.run(DraftInput(prepared, None))
            draft_before = deepcopy(draft)
            result = probing.run(draft)
            assert result.captured.planning.focus_actor == actor
            assert result.captured.planning.focus_front == front
            texts.append(result.system)
            assert draft == draft_before and state == before and lock.locked()
        assert not lock.locked()
    assert len(inputs) == len(texts) == 2
    assert inputs[0] == inputs[1] == RoleInput(("Synthetic Ada", "Synthetic Bo"), "")
    assert texts[0] == texts[1]
    assert "Body name is not the public identity" not in texts[0]
