from ..contracts import Checkpoint
from .contracts import EncodedCheckpoint
from .pipeline import Pipe


def run(initial: Checkpoint) -> EncodedCheckpoint:
    # fmt: off
    return (
        Pipe.get(initial)
            .confirm_version()
                .validate_and_encode()
                    .materialize()
    )
    # fmt: on
