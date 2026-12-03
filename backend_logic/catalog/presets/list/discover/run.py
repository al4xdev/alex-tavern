from ..contracts import Candidate
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> tuple[Candidate, ...]:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .prepare_user_directory(directory="presets", mode=0o700)
                    .read_builtin_entries(directory="characters", pattern="*.json")
                        .read_user_entries(pattern="*.json")
                            .order_sources()
                                .materialize()
    )
    # fmt: on
