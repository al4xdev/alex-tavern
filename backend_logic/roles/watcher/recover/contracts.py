from dataclasses import dataclass
from typing import Literal

from backend_logic.sessions.state.contracts import SessionState

type RecoveryRung = Literal[
    "none",
    "execute_promised_transition",
    "adjudicate_attempt",
    "reincorporate_thread",
    "allow_silence",
    "causal_disruption",
]

AGENT = "watcher:causal_intervention"
SCHEMA_NAME = "watcher_causal_intervention"


@dataclass(frozen=True, repr=False)
class Input:
    state: SessionState
    turn_number: int
    enabled: bool = False
    quiet_threshold: int = 2
    refractory_turns: int = 3


@dataclass(frozen=True, repr=False)
class Output:
    rung: RecoveryRung
    event_now: str | None
