from ..contracts import SessionState
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> SessionState:
    # fmt: off
    return (
        Pipe.get(initial)
            .confirm_version()
                .decode_current_record()
                    .admit_domain()
                        .confirm_identity()
                            .materialize()
    )
    # fmt: on
