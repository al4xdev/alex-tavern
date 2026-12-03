from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> None:
    """Pure; raises ValueError on the first domain violation of a decoded session."""
    # fmt: off
    (
        Pipe.get(initial)
            .admit_worlds()
                .admit_current()
                    .admit_presence_edits()
                        .admit_history()
                            .materialize()
    )
    # fmt: on
