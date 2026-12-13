from typing import Protocol

from backend_logic.extensions.conversation_translator import boundaries

from backend_logic.sessions.reader.contracts import ReaderState


class Present(Protocol):
    async def __call__(self, initial: ReaderState) -> ReaderState: ...


def wrap(original_run: Present) -> Present:
    async def run(initial: ReaderState) -> ReaderState:
        # Inner layers first; the translation is the last change the reader's text gets.
        return await boundaries.translate_state(await original_run(initial))

    return run
