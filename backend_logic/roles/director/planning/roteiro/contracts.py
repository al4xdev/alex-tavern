from dataclasses import dataclass
from typing import Literal, Protocol

from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.world.fronts.contracts import FrontEvent

type PlanningMode = Literal["maintain", "finalize", "event"]
type DecisionAction = Literal[
    "compile", "maintain", "act_deadline", "resolve_front", "event_rewrite"
]

AGENT_COMPILE = "roteiro:compile"
AGENT_REPLAN = "roteiro:replan"
AGENT_EVENT = "roteiro:event"
SCHEMA_NAME = "roteiro_front_plan"


class RoteiroDecisionSink(Protocol):
    def __call__(
        self,
        session_id: SessionId,
        turn_number: int,
        action: DecisionAction,
        reason: str,
        front_ids: tuple[str, ...],
        front_revision: int,
        evidence_event_ids: tuple[str, ...],
        /,
    ) -> None: ...


@dataclass(frozen=True, repr=False)
class Input:
    state: SessionState
    turn_number: int
    mode: PlanningMode
    roteiro_enabled: bool = False
    first_beat: bool = True
    accepted_events: tuple[FrontEvent, ...] = ()
    deadline_ref: str | None = None
    resolved_front_ids: tuple[str, ...] = ()
    # mode "event" only: the binding manual future-event request (ref
    # rewrite_future_from_event); it runs even when roteiro_enabled is off.
    event: str = ""


@dataclass(frozen=True, repr=False)
class Output:
    due_event: str | None
    ran: bool
