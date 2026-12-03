from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> tuple[str, ...]:
    # fmt: off
    return (
        Pipe.get(initial)
            .describe_global()
                .describe_front()
                    .describe_beat()
                        .materialize()
    )
    # fmt: on
