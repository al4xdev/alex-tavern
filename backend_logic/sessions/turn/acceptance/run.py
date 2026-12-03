from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    """Still before planning/hooks/protected admission/revision/publication/presentation.

    A reported accepted count is a caller precondition, not verified world authority.
    This child never writes, increments revision, finalizes planning or reports a commit.
    """
    # fmt: off
    return (
        Pipe.get(initial)
            .select()
                .materialize()
    )
    # fmt: on
