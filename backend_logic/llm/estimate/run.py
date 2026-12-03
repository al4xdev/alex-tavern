from ..request.contracts import PromptMessage
from .contracts import PromptEstimate
from .pipeline import Pipe


def run(initial: tuple[PromptMessage, ...]) -> PromptEstimate:
    # fmt: off
    return (
        Pipe.get(initial)
            .measure()
                .approximate()
                    .materialize()
    )
    # fmt: on
