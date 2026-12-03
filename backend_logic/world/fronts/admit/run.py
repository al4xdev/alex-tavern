from ..contracts import FrontState
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> FrontState:
    # fmt: off
    return (
        Pipe.get(initial)
            .check_revisions()
                .validate_graphs()
                    .check_fronts()
                        .check_beats()
                            .check_events()
                                .check_decisions()
                                    .materialize()
    )
    # fmt: on
