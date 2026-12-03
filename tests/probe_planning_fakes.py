"""Synthetic state and typed input ports; no decoder, files, plugins or Source imports.

The capture input slice matches S5. History is a valid D logical-input fixture,
not a claimed Source wire/history replica. Real snapshot/prepare/draft own copies.
"""

from dataclasses import dataclass

from session_state_fakes import case as session_case
from test_director_capture_source_s5_observations import Case, source_input_slice

from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.history import HistoryRecord, InputHistory, InputRecord
from backend_logic.sessions.turn.input.contracts import (
    EffectiveObservation,
    InputContext,
    InputTexts,
    Submission,
    SubmittedObservation,
)
from backend_logic.sessions.turn.input.snapshot import run as snapshots
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.characters.contracts import ActorId


def make_state(case: Case) -> SessionState:
    state = session_case("probe-planning", 0, "synthetic unused seed").state
    source = source_input_slice(case)
    state.characters = source.characters
    state.scene = source.scene
    state.front_state = source.front_state
    state.durable_state = source.durable_state
    state.narrative_tick = 9
    state.history = InputHistory(
        3,
        [
            InputRecord(
                4,
                snapshots.run(state),
                None,
                [
                    HistoryRecord(
                        ActorId("C1"), "Synthetic prior speech", "speech", False, None, "zone"
                    )
                ],
            )
        ],
    )
    state.history.validate()
    return state


def submission(case: Case) -> Submission:
    skip = case == "skip-first"
    return Submission(
        InputTexts("" if skip else "  synthetic hello  ", "", "", ""),
        "C2" if case == "forced-other" else None,
        skip,
        None,
        None,
    )


@dataclass
class PassThrough:
    locks: LockRegistry
    trace: list[str]

    async def filter(self, initial: InputTexts, *, context: InputContext) -> InputTexts:
        assert self.locks.session(context.state.session_id).locked()
        self.trace.append("filter")
        return initial


@dataclass
class Observer:
    locks: LockRegistry
    trace: list[str]

    def submitted(self, initial: SubmittedObservation) -> None:
        assert self.locks.session(initial.session_id).locked()
        self.trace.append("submitted")

    def effective(self, initial: EffectiveObservation) -> None:
        assert self.locks.session(initial.session_id).locked()
        self.trace.append("effective")
