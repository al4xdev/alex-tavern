from dataclasses import dataclass, field

from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import JsonValue

from ...contracts import CharacterDraft, Source


@dataclass(repr=False)
class Container:
    input: Source | None = None
    plugin_id: PluginId | None = None
    # The conversation sent to the model; a correction appends to it.
    messages: list[JsonValue] = field(default_factory=list)
    answer: JsonValue = None
    answered: bool = False
    draft: CharacterDraft | None = None
    # Sorted semantic violations of `draft`; None until inspected.
    violations: tuple[str, ...] | None = None
    corrected: bool = False
