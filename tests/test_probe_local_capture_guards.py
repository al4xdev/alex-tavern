"""Required-local failure is not equivalent to the valid unscoped None result."""

from copy import deepcopy
from typing import Literal

import pytest
from local_capture_fakes import local_state
from probe_planning_fakes import Observer, PassThrough, submission

from backend_logic.roles.director.local.capture import run as local
from backend_logic.roles.director.local.capture.contracts import Input, LocalContext
from backend_logic.sessions.compaction.automatic.probe.capture import run as probing
from backend_logic.sessions.compaction.automatic.probe.capture.pipeline import Pipe
from backend_logic.sessions.turn.draft import run as drafting
from backend_logic.sessions.turn.draft.contracts import Input as DraftInput
from backend_logic.sessions.turn.input.check import run as checking
from backend_logic.sessions.turn.prepare import run as preparing
from backend_logic.sessions.turn.prepare.contracts import Input as PrepareInput
from backend_logic.storage.locks import LockRegistry


@pytest.mark.parametrize("case", ("no-front", "populated-control"))
async def test_required_local_cannot_be_silently_dropped_or_invented(
    monkeypatch: pytest.MonkeyPatch,
    case: Literal["no-front", "populated-control"],
) -> None:
    state = local_state(case)
    before = deepcopy(state)
    locks = LockRegistry()
    lock = locks.session(state.session_id)
    trace: list[str] = []

    def wrong_presence(initial: Input) -> LocalContext | None:
        assert lock.locked()
        if initial.front_id is not None:
            return None
        # Deliberately invalid child output; not a canonical admitted fixture.
        return LocalContext(0, 0, "frontA", "wrong scope", (), (), (), (), "", frozenset())

    monkeypatch.setattr(local, "run", wrong_presence)
    async with lock:
        prepared = await preparing.run(
            PrepareInput(state, checking.run(submission(case))),
            input_filter=PassThrough(locks, trace),
            observer=Observer(locks, trace),
            new_operation_id=lambda: "synthetic-required-local",
        )
        prepared_before = deepcopy(prepared)
        draft = drafting.run(DraftInput(prepared, None))
        draft_before = deepcopy(draft)
        with pytest.raises(RuntimeError, match="presence disagrees"):
            probing.run(draft)
        prefix = Pipe.get(draft).capture_planning().capture_physical()
        with pytest.raises(RuntimeError, match="not completed"):
            prefix.materialize()
        with pytest.raises(RuntimeError, match="event handoffs"):
            prefix.capture_local()
        prefix.select_local_events()
        with pytest.raises(RuntimeError, match="presence disagrees"):
            prefix.capture_local()
        assert not prefix.container.local_captured
        with pytest.raises(RuntimeError, match="not completed"):
            prefix.materialize()
        assert state == before and prepared == prepared_before and draft == draft_before
        assert trace == ["submitted", "filter", "effective"]
        assert locks.session(state.session_id) is lock and lock.locked()
    assert locks.session(state.session_id) is lock and not lock.locked()
