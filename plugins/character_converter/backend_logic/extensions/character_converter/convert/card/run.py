from backend_logic.commands.contracts import CommandFile

from ...contracts import Card
from .pipeline import Pipe


def run(initial: CommandFile) -> Card:
    """Read one uploaded open Character Card locally; no model, no I/O.

    Every refusal is a `CommandError` the client sees verbatim: unsupported file kind,
    damaged PNG (structure or CRC), ordinary PNG without card metadata, invalid base64 or
    JSON, unknown card structure, empty name.
    """
    # fmt: off
    return (
        Pipe.get(initial)
            .classify()
                .extract()
                    .decode()
                        .admit()
            .materialize()
    )
    # fmt: on
