from ...contracts import ReaderHistory
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> list[ReaderHistory]:
    # fmt: off
    return (
        Pipe.get(initial)
            .select_visible()
                .project_records()
                    .materialize()
    )
    # fmt: on
