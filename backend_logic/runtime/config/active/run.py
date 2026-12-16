from ..contracts import Configuration
from .contracts import ActiveConfiguration
from .pipeline import Pipe


def run(initial: Configuration) -> ActiveConfiguration:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .select_provider()
                    .snapshot_configuration()
                        .materialize()
    )
    # fmt: on
