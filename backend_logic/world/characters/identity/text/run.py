from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> str:
    """Pure lexical transform AFTER visibility; never a reader state or model context."""
    # fmt: off
    return (
        Pipe.get(initial)
            .prepare_view()
                .replace_people()
                    .replace_uncovered_ids()
                        .confirm_projection()
                            .materialize()
    )
    # fmt: on
