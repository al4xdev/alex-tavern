from dataclasses import dataclass

from backend_logic.commands.contracts import CommandFile, CommandRequest

from ..contracts import CharacterDraft, Source


@dataclass(repr=False)
class Container:
    input: CommandRequest | None = None
    preset_name: str | None = None
    # Exactly one of the two is set once the source is chosen.
    text: str | None = None
    file: CommandFile | None = None
    source: Source | None = None
    draft: CharacterDraft | None = None
