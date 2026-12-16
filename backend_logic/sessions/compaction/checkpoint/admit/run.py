from ....state.history import InputHistory
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> InputHistory:
    # fmt: off
    return (
        Pipe.get(initial)
            .confirm_metadata()
                .verify_hashes()
                    .materialize()
    )
    # fmt: on
