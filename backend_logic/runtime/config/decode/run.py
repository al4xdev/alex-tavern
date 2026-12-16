from backend_logic.storage.files import JsonValue

from ..contracts import Configuration
from ..providers.contracts import Registry
from .pipeline import Pipe


def run(initial: JsonValue, *, registry: Registry) -> Configuration:
    # fmt: off
    pipe = (
        Pipe
            .get(initial)
                .require_object()
                    .read_application()
                        .resolve_registry(registry=registry)
    )
    # fmt: on
    for spec in registry.entries:
        pipe.admit_provider(spec=spec)
    # fmt: off
    return (
        pipe
            .admit_active_secrets(registry=registry)
                .materialize(schema_version=2)
    )
    # fmt: on
