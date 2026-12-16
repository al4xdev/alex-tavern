from dataclasses import dataclass, field
from typing import Literal

from backend_logic.sessions.compaction.prepare.contracts import Report
from backend_logic.sessions.compaction.prepare.preparation.contracts import Prepared
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.turn.input.contracts import CheckedSubmission
from backend_logic.sessions.turn.prepare.contracts import PreparedInput
from backend_logic.sessions.turn.present.contracts import CanonicalBeat
from backend_logic.world.fronts.contracts import FrontState
from backend_logic.world.fronts.resolution.contracts import StopReason

from .contracts import AutomaticCompactionSummary, Input, TurnResult

type Stage = Literal[
    "empty",
    "checked",
    "prepared",
    "compacted",
    "input_persisted",
    "resolved",
    "published",
    "presented",
]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    checked: CheckedSubmission | None = None
    prepared: PreparedInput | None = None
    uncompacted: SessionState | None = None
    candidate: SessionState | None = None
    compaction_prepared: Prepared | None = None
    compaction_report: Report | None = None
    compaction_summary: AutomaticCompactionSummary = None
    before_input_fronts: FrontState | None = None
    beats: list[CanonicalBeat] = field(default_factory=list)
    stop_reason: StopReason = StopReason.BUDGET_REACHED
    # Any accepted beat consumed a world-injected event (turns_since_injected_event).
    injected_event: bool = False
    # Ref: publish only when a beat was accepted or the input itself was recorded.
    accepted: bool = False
    result: TurnResult | None = None
    stage: Stage = "empty"
