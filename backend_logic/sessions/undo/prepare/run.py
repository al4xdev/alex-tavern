from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    """Caller owns lock. Detached draft only; no canonical write or revision advance."""
    # fmt: off
    pipe = (
        Pipe.get(initial)
            .select_input()
                .confirm_checkpoint()
    )
    if pipe.container.owned is None:
        return pipe.materialize()
    return (
        pipe.restore_history()
            .restore_domain()
                .materialize()
    )
    # fmt: on
