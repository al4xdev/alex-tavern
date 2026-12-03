from ....state.history import HistoryRecord
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> list[HistoryRecord]:
    # fmt: off
    return (
        Pipe.get(initial)
            .scope_audience()
                .collect()
                    .materialize()
    )
    # fmt: on
