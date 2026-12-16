from ..contracts import ActiveConfiguration
from .pipeline import Pipe


def run(initial: ActiveConfiguration) -> ActiveConfiguration:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .detach_known_fields()
                    .snapshot_extension()
                        .confirm_snapshot()
                            .materialize()
    )
    # fmt: on
