from ...request.contracts import Text
from .contracts import Input, Output
from .pipeline import Pipe


def run(initial: Input) -> Output:
    pipe = Pipe.get(initial)
    if isinstance(initial.response, Text):
        pipe.preserve_text()
    else:
        pipe.decode_content().admit_content()
    return pipe.materialize()
