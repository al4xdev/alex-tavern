from ..contracts import Configuration
from .contracts import PrivateConfigDocument
from .pipeline import Pipe


def run(initial: Configuration) -> PrivateConfigDocument:
    pipe = Pipe.get(initial).encode_application()
    for name, record in initial.providers.items():
        pipe.encode_provider(name=name, record=record)
    return pipe.materialize()
