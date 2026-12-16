from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    # fmt: off
    return (
        Pipe.get(initial)
            .partition()
                .materialize()
    )
    # fmt: on
