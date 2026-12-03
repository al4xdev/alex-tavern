from .contracts import Input, RecordedRequest
from .pipeline import Pipe


def run(initial: Input) -> RecordedRequest:
    # fmt: off
    return (
        Pipe.get(initial)
            .admit_object()
                .decode()
                    .materialize()
    )
    # fmt: on
