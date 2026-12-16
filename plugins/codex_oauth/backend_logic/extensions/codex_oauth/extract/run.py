from backend_logic.llm.response.extract.contracts import ExtractedResponse
from backend_logic.llm.transport.envelope.contracts import Output as Envelope

from .pipeline import Pipe


def run(initial: Envelope) -> ExtractedResponse:
    # fmt: off
    return (
        Pipe.get(initial)
            .read_events()
                .require_completion()
                    .corroborate_parts()
                        .order_items()
                            .check_snapshot()
                                .read_text()
                                    .read_usage()
                                        .materialize()
    )
    # fmt: on
