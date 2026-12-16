from .contracts import Input, References
from .pipeline import Pipe


def run(initial: Input) -> References:
    # fmt: off
    return (
        Pipe.get(initial)
            .capture_names()
                .select_present()
                    .validate_scene()
                        .materialize()
    )
    # fmt: on
