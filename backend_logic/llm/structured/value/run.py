from .contracts import CheckedValue, Input, ValueResultError
from .pipeline import Pipe


def run(initial: Input) -> CheckedValue:
    # fmt: off
    pipe = (
        Pipe
            .get(initial)
                .check_local()
                    .select_children()
                        .validate_children()
    )
    # fmt: on
    try:
        return pipe.materialize()
    except Exception as error:
        raise ValueResultError(initial) from error
