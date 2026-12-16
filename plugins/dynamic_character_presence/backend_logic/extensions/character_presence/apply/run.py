from ..contracts import Applied, Rejected
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> Applied | Rejected:
    """Pure: reads the draft, never writes it."""
    # fmt: off
    return (
        Pipe.get(initial)
            .check_routing()
                .compose()
                    .admit()
                        .check_fronts()
                            .materialize()
    )
    # fmt: on
