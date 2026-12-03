"""A real preparation rejection must not cross the forced-selection boundary."""

from copy import deepcopy

import pytest
from local_capture_fakes import local_state
from physical_capture_fakes import baseline
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.references.forced import run as forcing
from backend_logic.roles.director.references.forced.contracts import ForcedReference, Input
from backend_logic.sessions.compaction.automatic.probe.user.forced import run as probing
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry


async def test_actual_prefix_rejection_never_reaches_forced_leaf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[Input] = []

    def forbidden(initial: Input) -> ForcedReference:
        calls.append(initial)
        raise AssertionError("Invalid preparation reached forced resolution")

    monkeypatch.setattr(forcing, "run", forbidden)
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
            new_operation_id=lambda: "synthetic-s10-rejection",
        )
        draft = drafting.run(DraftInput(initial, None))
        # Invalidate only the disposable draft to exercise the actual capture guard.
        next(iter(draft.state.characters.values())).mind.name = "Narrator"
        invalid_before = deepcopy(draft)
        with pytest.raises(ValueError, match="reserved public actor reference"):
            probing.run(draft)
        assert calls == [] and state == before and draft == invalid_before
        assert lock.locked()
    assert not lock.locked()
