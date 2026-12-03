from dataclasses import dataclass
from typing import Literal, Protocol

from ..contracts import Compacted, Report

type Stage = Literal[
    "checking",
    "summarizing",
    "model_completed",
    "before_commit",
    "checkpointing",
    "committing",
    "completed",
    "skipped",
    "failed",
]


@dataclass(frozen=True, repr=False)
class Event:
    """Never carries an exception message: a failure keeps only its type name.

    `result` is the non-compacted Report for `skipped` and the Compacted record for `completed`.
    """

    operation_id: str
    sequence: int
    stage: Stage
    completed_units: int
    total_units: int
    agent: str | None
    result: Report | Compacted | None
    error_type: str | None


class Sink(Protocol):
    def accept(self, event: Event) -> None: ...
