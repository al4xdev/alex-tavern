from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> None:
    # fmt: off
    return (
        Pipe.get(initial)
            .parse_url()
                .admit_host()
                    .materialize()
    )
    # fmt: on
