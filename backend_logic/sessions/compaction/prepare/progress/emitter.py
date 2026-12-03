from ..contracts import Compacted, Report
from .contracts import Event, Sink, Stage


class Emitter:
    """One operation's numbered events (Source `emit`, runner.py 3361-3386).

    Sequence starts at 1 and counts only emitted events. Without a sink nothing is built,
    so a caller that did not ask for progress pays nothing and fails nothing.
    """

    def __init__(self, operation_id: str, sink: Sink | None) -> None:
        self.operation_id = operation_id
        self.sink = sink
        self.sequence = 0

    def emit(
        self,
        stage: Stage,
        completed_units: int,
        total_units: int,
        *,
        agent: str | None = None,
        result: Report | Compacted | None = None,
        error: BaseException | None = None,
    ) -> None:
        if self.sink is None:
            return
        self.sequence += 1
        self.sink.accept(
            Event(
                self.operation_id,
                self.sequence,
                stage,
                completed_units,
                total_units,
                agent,
                result,
                type(error).__name__ if error is not None else None,
            )
        )
