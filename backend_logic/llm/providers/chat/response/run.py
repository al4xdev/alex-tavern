from ....response.extract.contracts import ExtractedResponse
from .contracts import Input
from .pipeline import Pipe


def run(initial: Input) -> ExtractedResponse:
    # fmt: off
    return (
        Pipe.get(initial)
            .read_content()
                .read_usage()
                    .read_cache()
                        .materialize()
    )
    # fmt: on
