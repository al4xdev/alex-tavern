from ..contracts import ApplicationSettings
from .contracts import Output
from .pipeline import Pipe


def run(initial: ApplicationSettings) -> Output:
    return Pipe.get(initial).encode_fields().materialize()
