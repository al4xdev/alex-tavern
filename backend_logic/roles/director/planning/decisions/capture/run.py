from .contracts import DecisionContext, Input
from .pipeline import Pipe


def run(initial: Input) -> DecisionContext:
    # fmt: off
    return (
        Pipe.get(initial)
            .validate_graph()
                .capture_references()
                    .capture_scope()
                        .materialize()
    )
    # fmt: on
