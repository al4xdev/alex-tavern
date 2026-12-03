from ..contracts import ActiveConfiguration
from .contracts import RequestDefaults
from .pipeline import Pipe


def run(initial: ActiveConfiguration) -> RequestDefaults:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .snapshot_configuration()
                    .materialize()
    )
    # fmt: on
