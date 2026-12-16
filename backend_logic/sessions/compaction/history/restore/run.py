from .contracts import Input, RestoredHistory
from .pipeline import Pipe


def run(initial: Input) -> RestoredHistory:
    """Pure history/summary draft; parent still resolves plugin conflicts, stack and publication."""
    # fmt: off
    return (
        Pipe.get(initial)
            .admit_checkpoint()
                .split_current()
                    .verify_current_hashes()
                        .stitch()
                            .materialize()
    )
    # fmt: on
