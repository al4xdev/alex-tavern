from typing import Protocol

from backend_logic.extensions.conversation_translator import boundaries

from backend_logic.sessions.presentation.contracts import SuggestionsPayload


class Present(Protocol):
    async def __call__(self, initial: SuggestionsPayload) -> SuggestionsPayload: ...


def wrap(original_run: Present) -> Present:
    async def run(initial: SuggestionsPayload) -> SuggestionsPayload:
        # Inner layers first; the translation is the last change the reader's text gets.
        return await boundaries.translate_suggestions(await original_run(initial))

    return run
