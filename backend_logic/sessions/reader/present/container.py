from dataclasses import dataclass

from backend_logic.presentation.contracts import OutputTexts

from ..contracts import ReaderState


@dataclass(repr=False)
class Container:
    input: ReaderState | None = None
    prepared: ReaderState | None = None
    selected: OutputTexts | None = None
    transformed: OutputTexts | None = None
    output: ReaderState | None = None
