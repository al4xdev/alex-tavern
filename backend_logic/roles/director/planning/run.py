from .contracts import Input, PlanningContext
from .pipeline import Pipe


def run(initial: Input) -> PlanningContext:
    # fmt: off
    return (
        Pipe.get(initial)
            .capture_decisions()
                .describe_direction()
                    .project_decisions()
                        .compose()
                            .materialize()
    )
    # fmt: on
