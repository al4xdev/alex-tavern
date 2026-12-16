from ..contracts import Proposal
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> Proposal:
    """Pure. Never raises for model content: a bad proposal is `Rejected`, not a failed beat."""
    # fmt: off
    return (
        Pipe.get(initial)
            .shape()
                .resolve()
                    .materialize()
    )
    # fmt: on
