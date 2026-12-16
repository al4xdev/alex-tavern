from ..contracts import SessionState
from .contracts import EncodedState
from .pipeline import Pipe


def run(initial: SessionState) -> EncodedState:
    # fmt: off
    return (
        Pipe.get(initial)
            .confirm_version()
                .validate_and_encode()
                    .materialize()
    )
    # fmt: on
