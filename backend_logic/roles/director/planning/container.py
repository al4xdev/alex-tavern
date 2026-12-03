from dataclasses import dataclass

from .contracts import Input
from .decisions.capture.contracts import DecisionContext


@dataclass
class Container:
    input: Input | None = None
    decision_context: DecisionContext | None = None
    direction_lines: tuple[str, ...] | None = None
    direction_described: bool = False
    decision_lines: tuple[str, str] | None = None
    director_lines: tuple[str, ...] | None = None
