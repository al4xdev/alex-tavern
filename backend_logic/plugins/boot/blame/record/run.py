from pathlib import Path

from backend_logic.plugins.boot.blame.contracts import BlameRecord

from .contracts import Input
from .pipeline import Pipe


def run(initial: Input, *, data_root: Path) -> BlameRecord:
    """Merge the new blame into the current fingerprint's record and publish it atomically."""
    # fmt: off
    return (
        Pipe.get(initial)
            .read_previous(data_root=data_root)
                .merge()
                    .write(data_root=data_root)
            .materialize()
    )
    # fmt: on
