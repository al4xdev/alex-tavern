from typing import Protocol

from backend_logic.extensions.grammar_tools.correct import run as correcting

from ..contracts import InputTexts


class Transform(Protocol):
    async def __call__(self, initial: InputTexts) -> InputTexts: ...


def wrap(original_run: Transform) -> Transform:
    async def run(initial: InputTexts) -> InputTexts:
        # Inner layers (and the core) first, then the correction: a wrapper planned after
        # this plugin (the translator) receives the corrected source-language text.
        return await correcting.run(await original_run(initial))

    return run
