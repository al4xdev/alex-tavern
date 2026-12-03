from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> list[str]:
    """Return every operational-ontology phrase found in ``initial.text``, in order."""
    return Pipe.get(initial).scan().materialize()
