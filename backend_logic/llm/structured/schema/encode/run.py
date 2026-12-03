from ..contracts import AdmittedSchema, SchemaDocument
from .pipeline import Pipe


def run(initial: AdmittedSchema) -> SchemaDocument:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .emit_local()
                    .encode_children()
                        .materialize()
    )
    # fmt: on
