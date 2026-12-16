"""Public authored-document decoding composition; transformations are explicit stubs."""

from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .require_object()
                    .decode_authored_fields()
                        .materialize()
    )
    # fmt: on
