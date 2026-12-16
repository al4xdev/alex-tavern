from backend_logic.llm.request.contracts import AdapterInput, PreparedRequest

from .pipeline import Pipe


def run(initial: AdapterInput) -> PreparedRequest:
    # fmt: off
    return (
        Pipe.get(initial)
            .adapt_semantics()
                .select_destination()
                    .assemble()
                        .materialize()
    )
    # fmt: on
