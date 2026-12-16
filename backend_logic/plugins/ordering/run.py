from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    """Exclude unsatisfiable plugins with a reason; order the rest deterministically."""
    # fmt: off
    return (
        Pipe.get(initial)
            .check_requirements()
                .exclude_cycles()
                    .add_order_hints()
                        .sort()
            .materialize()
    )
    # fmt: on
