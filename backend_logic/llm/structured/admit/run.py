from .contracts import AdmissionResultError, Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    # fmt: off
    pipe = (
        Pipe
            .get(initial)
                .require_root()
                    .validate_schema()
    )
    # fmt: on
    try:
        return pipe.materialize()
    except Exception as error:
        raise AdmissionResultError(initial, pipe.container.checked) from error
