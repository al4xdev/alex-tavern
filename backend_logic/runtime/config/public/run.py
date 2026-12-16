"""Project an owner-held stable config snapshot; no registry/config reload or file access."""

from ..contracts import Configuration
from .contracts import Output
from .pipeline import Pipe


def run(initial: Configuration) -> Output:
    pipe = Pipe.get(initial).encode_application()
    for name, record in initial.providers.items():
        pipe.project_provider(name=name, record=record)
    return pipe.compose().verify_public().materialize()
