from ..contracts import PresetName
from .pipeline import Pipe


def run(initial: str, *, max_length: int) -> PresetName:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .strip_whitespace()
                    .validate_grammar(
                        pattern=r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$",
                        max_length=max_length,
                    )
                        .materialize()
    )
    # fmt: on
