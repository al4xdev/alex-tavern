from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> None:
    # fmt: off
    return (
        Pipe.get(initial)
            .declare()
                .check()
                    .materialize()
    )
    # fmt: on
