from ..contracts import FrontState
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> FrontState:
    """Pure; returns a detached front state (the same value, revision kept, if unchanged)."""
    # fmt: off
    return (
        Pipe.get(initial)
            .reconcile()
                .advance_revision()
                    .materialize()
    )
    # fmt: on
