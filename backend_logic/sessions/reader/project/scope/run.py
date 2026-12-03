from ..contracts import Input, Scope
from .pipeline import Pipe


def run(initial: Input) -> Scope:
    # fmt: off
    return (
        Pipe.get(initial)
            .capture_identities()
                .project_labels()
                    .materialize()
    )
    # fmt: on
