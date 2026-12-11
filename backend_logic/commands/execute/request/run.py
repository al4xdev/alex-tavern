from ...contracts import CommandRequest
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> CommandRequest:
    """Source `CommandRegistry._validated_payload`: CommandError(code, message, field)."""
    # fmt: off
    return (
        Pipe.get(initial)
            .reject_unknown()
                .admit_values()
                .admit_files()
        .materialize()
    )
    # fmt: on
