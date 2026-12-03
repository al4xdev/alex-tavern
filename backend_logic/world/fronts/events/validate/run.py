from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> None:
    Pipe.get(initial).validate_shape().validate_receipts().materialize()
