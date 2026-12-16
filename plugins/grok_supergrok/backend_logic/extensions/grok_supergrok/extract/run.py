from backend_logic.llm.response.extract.contracts import ExtractedResponse
from backend_logic.llm.transport.envelope.contracts import Output as Envelope

from .pipeline import Pipe


def run(initial: Envelope) -> ExtractedResponse:
    # fmt: off
    return (
        Pipe.get(initial)
            .require_completed()
                .read_text()
                    .read_usage()
                        .materialize()
    )
    # fmt: on
