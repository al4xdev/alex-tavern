from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    """Pure over the loaded state and listing; reads no file and keeps no reference to it."""
    # fmt: off
    return (
        Pipe.get(initial)
            .identify()
                .bind()
                    .copy_before()
                        .reference()
                            .materialize()
    )
    # fmt: on
