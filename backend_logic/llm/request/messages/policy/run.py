from ...contracts import PromptMessage
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> tuple[PromptMessage, ...]:
    # fmt: off
    return (
        Pipe.get(initial)
            .detach()
                .instruct()
                    .classify()
                        .materialize()
    )
    # fmt: on
