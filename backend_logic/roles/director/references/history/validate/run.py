from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> None:
    return Pipe.get(initial).validate_records().materialize()
