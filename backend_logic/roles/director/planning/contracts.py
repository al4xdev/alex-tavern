from dataclasses import dataclass

from backend_logic.world.direction.contracts import Direction

from .decisions.capture.contracts import DecisionContext
from .decisions.capture.contracts import Input as CaptureInput


@dataclass(frozen=True, repr=False)
class Input:
    """Caller owns its isolated draft and supplies focus, not human control ownership."""

    capture: CaptureInput
    direction: Direction | None
    extra_context: tuple[str, ...]


@dataclass(frozen=True, repr=False)
class PlanningContext:
    """Private program result, NOT a model payload.

    Only line fields are planning text. decision_context contains private IDs and
    must never be serialized wholesale. This is not a complete prompt/request.
    """

    decision_context: DecisionContext
    director_lines: tuple[str, ...]
    direction_lines: tuple[str, ...] | None
