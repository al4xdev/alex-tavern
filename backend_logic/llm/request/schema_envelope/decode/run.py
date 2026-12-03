from backend_logic.storage.files import JsonValue

from ...contracts import SchemaResponse
from .pipeline import Pipe


def run(initial: JsonValue) -> SchemaResponse:
    # fmt: off
    return (
        Pipe.get(initial)
            .admit_envelope()
                .decode_definition()
                    .classify()
                        .materialize()
    )
    # fmt: on
