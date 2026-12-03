from ...contracts import SchemaEnvelopeDocument, SchemaResponse
from .pipeline import Pipe


def run(initial: SchemaResponse) -> SchemaEnvelopeDocument:
    # fmt: off
    return (
        Pipe.get(initial)
            .encode_definition()
                .assemble()
                    .materialize()
    )
    # fmt: on
