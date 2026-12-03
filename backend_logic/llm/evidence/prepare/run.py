from ..contracts import Input, SanitizedRecord
from .pipeline import Pipe


def run(initial: Input) -> SanitizedRecord:
    return Pipe.get(initial).project().sanitize().materialize()
