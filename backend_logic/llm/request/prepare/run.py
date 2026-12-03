from ..contracts import Adapter, Fresh, Input, Output
from .pipeline import Pipe


def run(initial: Input, *, adapter: Adapter) -> Output:
    pipe = Pipe.get(initial).require_adapter(adapter=adapter)
    if isinstance(initial, Fresh):
        # fmt: off
        (
            pipe
                .instruct(punctuation_instruction=
                    "Do not use Unicode em dash (U+2014) or en dash (U+2013) "
                    "anywhere in your writing; "
                    "use commas, periods, or parentheses instead."
                )
                    .encode_schema()
                        .adapt(adapter=adapter)
        )
        # fmt: on
    else:
        pipe.take_recorded()
    return pipe.detach_candidate().verify(adapter=adapter).materialize()
