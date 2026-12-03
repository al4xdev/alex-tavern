from backend_logic.storage.files import JsonValue

from ..contracts import AdmittedSchema, DefinitionIdentity
from .pipeline import Pipe


def run(
    initial: JsonValue,
    *,
    ancestors: frozenset[DefinitionIdentity] = frozenset(),
) -> AdmittedSchema:
    # fmt: off
    return (
        Pipe
            .get(initial)
                .read_local(ancestors=ancestors)
                    .decode_children()
                        .materialize()
    )
    # fmt: on
