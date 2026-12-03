from ..contracts import Registry
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> Registry:
    # fmt: off
    return (
        Pipe.get(initial)
            .validate_identities()
                .register()
                    .materialize()
    )
    # fmt: on
