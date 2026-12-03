"""Real earlier admission failure cannot cross the S13 scene rendering boundary."""

from copy import deepcopy

import pytest
from local_capture_fakes import local_state
from physical_capture_fakes import baseline
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.prompts.user.scene import run as rendering
from backend_logic.roles.director.prompts.user.scene.contracts import Input, UserScene
from backend_logic.sessions.compaction.automatic.probe.user.scene import run as probing
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry


async def test_actual_admission_rejection_never_reaches_scene(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[Input] = []

    def forbidden(initial: Input) -> UserScene:
        calls.append(initial)
        raise AssertionError("Invalid preparation reached S13 scene rendering")

    monkeypatch.setattr(rendering, "run", forbidden)
    state = local_state("populated-control")
    before = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []
    async with lock:
        initial = await preparing.run(
            PrepareInput(state, checking.run(submission(baseline("populated-control")))),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-s13-rejection",
        )
        draft = drafting.run(DraftInput(initial, None))
        next(iter(draft.state.characters.values())).mind.name = "Narrator"
        invalid_before = deepcopy(draft)
        with pytest.raises(ValueError, match="reserved public actor reference"):
            probing.run(draft)
        assert calls == [] and state == before and draft == invalid_before
        assert lock.locked()
        assert trace == ["submitted", "filter", "effective"]
    assert not lock.locked()
