from ..contracts import Provider
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> Provider:
    # fmt: off
    return (
        Pipe.get(initial)
            .validate_membership()
                .select()
                    .materialize()
    )
    # fmt: on
