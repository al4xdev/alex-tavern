from ...providers.contracts import Registry
from .contracts import Input, UpdateCandidate
from .pipeline import Pipe


def run(initial: Input, *, registry: Registry) -> UpdateCandidate:
    pipe = Pipe.get(initial).detach_submission().use_server_schema()
    for spec in registry.entries:
        pipe.preserve_provider_secrets(spec=spec)
    return pipe.materialize(registry=registry)
