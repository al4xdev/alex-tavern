from .contracts import ExtractedResponse, ExtractionResultError, Extractor, Input
from .pipeline import Pipe


def run(initial: Input, *, extractor: Extractor) -> ExtractedResponse:
    # fmt: off
    pipe = (
        Pipe.get(initial)
            .require_provider(extractor=extractor)
                .extract(extractor=extractor)
    )
    # fmt: on
    if pipe.container.extracted is None:
        raise RuntimeError("extraction completed without candidate")
    try:
        return pipe.confirm().materialize()
    except Exception as error:
        raise ExtractionResultError(initial, pipe.container.extracted) from error
