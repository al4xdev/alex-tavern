from .contracts import Audience, Input
from .pipeline import Pipe


def run(initial: Input) -> Audience:
    # fmt: off
    return (
        Pipe.get(initial)
            .prepare_candidates()
                .assess_hearers()
                    .scope()
                        .materialize()
    )
    # fmt: on
