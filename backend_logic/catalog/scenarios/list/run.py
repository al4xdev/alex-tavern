"""Public user-scenario listing with explicit local discovery choices."""

from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .resolve_directory(relative="scenarios")
                    .prepare_directory(mode=0o700)
                        .read_entries()
                            .select_names(suffix=".json")
                                .sort_names()
                                    .materialize()
    )
    # fmt: on
