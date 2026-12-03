from typing import Literal

type Operation = Literal["turn", "history", "state", "suggestions", "opening-suggestions"]


class BoundaryError(RuntimeError):
    def __init__(
        self,
        phase: Literal["input", "output"],
        operation: Operation,
        *,
        operation_id: str | None,
        committed: bool,
    ) -> None:
        self.phase = phase
        self.operation = operation
        self.operation_id = operation_id
        self.committed = committed
        super().__init__(f"The required {phase} transformation failed. Try again.")
