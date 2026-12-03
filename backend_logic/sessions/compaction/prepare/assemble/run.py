from .contracts import Assembled, HistoryEncoder, Input
from .pipeline import Pipe


def run(initial: Input, *, encode: HistoryEncoder) -> Assembled:
    """Pure: no clock, no I/O. Publication (files, revision) belongs to the next segment."""
    # fmt: off
    return (
        Pipe.get(initial)
            .confirm_inputs()
                .diff_plugins()
                    .hash_states(encode)
                        .bind()
                            .materialize()
    )
    # fmt: on
