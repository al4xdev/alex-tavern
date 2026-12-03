from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .resolve_directory(relative="scenarios")
                    .read_entries()
                        .select_names(suffix=".json")
                            .sort_names()
                                .materialize()
    )
    # fmt: on
