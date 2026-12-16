from .contracts import EncodedLine, Input
from .pipeline import Pipe


def run(initial: Input) -> EncodedLine:
    # fmt: off
    return (
        Pipe.get(initial)
            .project()
                .serialize()
                    .materialize()
    )
    # fmt: on
