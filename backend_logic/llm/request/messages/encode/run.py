from ...contracts import MessageDocument, PromptMessage
from .pipeline import Pipe


def run(initial: tuple[PromptMessage, ...]) -> tuple[MessageDocument, ...]:
    # fmt: off
    return (
        Pipe.get(initial)
            .serialize()
                .materialize()
    )
    # fmt: on
