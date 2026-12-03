from backend_logic.world.perception.scope.contracts import ScopedEvent

from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> tuple[ScopedEvent, ...]:
    # fmt: off
    return (
        Pipe.get(initial)
            .capture_references()
                .decode_proposals()
                    .scope_occurrences()
                        .materialize()
    )
    # fmt: on
