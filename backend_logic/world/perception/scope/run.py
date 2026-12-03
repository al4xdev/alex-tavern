from .contracts import Input, ScopedEvent
from .pipeline import Pipe


def run(initial: Input) -> tuple[ScopedEvent, ...]:
    # fmt: off
    return (
        Pipe.get(initial)
            .select_occurrences()
                .scope_witnesses()
                    .materialize()
    )
    # fmt: on
