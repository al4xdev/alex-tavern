from typing import Protocol

from backend_logic.extensions.conversation_translator import boundaries

from backend_logic.sessions.turn.input.contracts import InputTexts


class Transform(Protocol):
    async def __call__(self, initial: InputTexts) -> InputTexts: ...


def wrap(original_run: Transform) -> Transform:
    async def run(initial: InputTexts) -> InputTexts:
        # Planned after grammar-tools when both are active: the correction (an inner layer)
        # runs on the Portuguese text, then this wrapper hands English to the engine.
        return await boundaries.translate_input(await original_run(initial))

    return run
