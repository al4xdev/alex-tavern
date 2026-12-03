from dataclasses import dataclass

from backend_logic.runtime.config.application.contracts import AutoEventPolicy
from backend_logic.sessions.state.contracts import SessionState

AGENT = "drive:event_seed"
SCHEMA_NAME = "drive_event_seed"


@dataclass(frozen=True, repr=False)
class Input:
    """Ref drive.py (Task 33): CODE decides WHEN, a small call writes only WHAT.

    Precondition: `state` is the turn draft after the input was persisted (the roll
    is seeded by the next turn number derived from its recorded history).
    """

    state: SessionState
    turn_number: int
    policy: AutoEventPolicy


@dataclass(frozen=True)
class DriveDecision:
    """Ref log_drive_decision fields; probability/roll rounded to 4 places."""

    fired: bool
    probability: float
    quiet_turns: int
    roll: float


@dataclass(frozen=True)
class Output:
    decision: DriveDecision
    # The external world event for the blind Director; "" when not fired or empty.
    event_seed: str
