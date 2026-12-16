from ....state.contracts import SessionState
from ....state.history import UndoSnapshot
from .pipeline import Pipe


def run(initial: SessionState) -> UndoSnapshot:
    # fmt: off
    return (
        Pipe.get(initial)
            .capture()
                .materialize()
    )
    # fmt: on
