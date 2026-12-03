from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    # fmt: off
    return (
        Pipe.get(initial)
            .confirm_documents()
                .diff()
                    .materialize()
    )
    # fmt: on
