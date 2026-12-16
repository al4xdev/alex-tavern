from backend_logic.storage.files import JsonValue

from ...contracts import PromptMessage
from .pipeline import Pipe


def run(initial: JsonValue) -> tuple[PromptMessage, ...]:
    # fmt: off
    return (
        Pipe.get(initial)
            .admit_documents()
                .classify()
                    .materialize()
    )
    # fmt: on
