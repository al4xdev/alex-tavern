from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> None:
    # fmt: off
    (
        Pipe.get(initial)
            .validate_shape()
                .validate_counters()
                    .validate_identities()
                        .validate_dependencies()
                            .validate_decisions()
                                .validate_events()
                                    .validate_fronts()
                                        .validate_successors()
                                            .materialize()
    )
    # fmt: on
