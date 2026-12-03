from ..capture.contracts import DecisionContext
from .pipeline import Pipe


def run(initial: DecisionContext) -> tuple[str, str]:
    # fmt: off
    return (
        Pipe.get(initial)
            .index_references()
                .project_pending()
                    .render()
                        .materialize()
    )
    # fmt: on
