from ..contracts import ReaderState
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> ReaderState:
    # fmt: off
    return (
        Pipe.get(initial)
            .prepare_scope()
                .project_history()
                    .project_events()
                        .project_scene()
                            .project_decisions()
                                .materialize()
    )
    # fmt: on
