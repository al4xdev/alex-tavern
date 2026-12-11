from pathlib import Path

from backend_logic.plugins.journal.contracts import Output, ReadInput

from .pipeline import Pipe


def run(initial: ReadInput, *, data_root: Path) -> Output:
    """The newest matching events, oldest first; a missing journal reads as empty."""
    # fmt: off
    return (
        Pipe.get(initial)
            .read_lines(data_root=data_root)
                .decode_events()
            .materialize()
    )
    # fmt: on
