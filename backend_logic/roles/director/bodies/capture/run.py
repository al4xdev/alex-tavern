from .contracts import CapturedBody, Input
from .pipeline import Pipe


def run(initial: Input) -> tuple[CapturedBody, ...]:
    # fmt: off
    return (
        Pipe.get(initial)
            .capture_references()
                .capture_bodies()
                    .materialize()
    )
    # fmt: on
