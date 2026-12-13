import re
from typing import Self

from backend_logic.commands.contracts import CommandError, CommandRequest
from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import JsonValue

from ..contracts import CardChunk, CardVersion, FreeText, Source, SourceFormat
from .card import run as reading_card
from .container import Container
from .draft import run as drafting

_PNG_FORMATS: dict[tuple[CardVersion, CardChunk], SourceFormat] = {
    ("v1", "ccv3"): "v1-png-ccv3",
    ("v1", "chara"): "v1-png-chara",
    ("v2", "ccv3"): "v2-png-ccv3",
    ("v2", "chara"): "v2-png-chara",
    ("v3", "ccv3"): "v3-png-ccv3",
    ("v3", "chara"): "v3-png-chara",
}


def _source_format(source: Source) -> SourceFormat:
    if isinstance(source, FreeText):
        return "text"
    if source.chunk is None:
        return source.version
    return _PNG_FORMATS[(source.version, source.chunk)]


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: CommandRequest) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _input(self) -> CommandRequest:
        if self.container.input is None:
            raise RuntimeError("conversion requires the admitted command request")
        return self.container.input

    def admit_preset_name(self) -> Self:
        """The core already required and stripped it; the preset grammar is ours."""
        name = self._input().values["preset-name"]
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?", name):
            raise CommandError(
                "invalid_preset_name",
                "Preset name must use 1-64 lowercase letters, numbers, or hyphens.",
                field="preset-name",
            )
        self.container.preset_name = name
        return self

    def choose_source(self) -> Self:
        initial = self._input()
        text = initial.values.get("source-text", "")
        file = initial.files.get("source-file")
        if bool(text) == (file is not None):
            raise CommandError(
                "choose_one_source",
                "Paste a character description or choose one PNG/JSON file, but not both.",
            )
        self.container.text = text or None
        self.container.file = file
        return self

    def read_source(self) -> Self:
        text, file = self.container.text, self.container.file
        if text is not None:
            self.container.source = FreeText(text)
        elif file is not None:
            self.container.source = reading_card.run(file)
        else:
            raise RuntimeError("the source is read after it is chosen")
        return self

    async def convert(self, *, plugin_id: PluginId) -> Self:
        source = self.container.source
        if source is None:
            raise RuntimeError("conversion follows the source reading")
        self.container.draft = await drafting.run(source, plugin_id=plugin_id)
        return self

    def materialize(self) -> dict[str, JsonValue]:
        """The `core/character-preset-draft` result the core frontend opens for review."""
        preset_name, source, draft = (
            self.container.preset_name,
            self.container.source,
            self.container.draft,
        )
        if preset_name is None or source is None or draft is None:
            raise RuntimeError("conversion is incomplete")
        knowledge: list[JsonValue] = list(draft.mind.knowledge)
        return {
            "preset_name": preset_name,
            "character": {
                "mind": {
                    "name": draft.mind.name,
                    "personality": draft.mind.personality,
                    "knowledge": knowledge,
                    "current_mood": draft.mind.current_mood,
                },
                "body": {
                    "name": draft.body.name,
                    "physical_description": draft.body.physical_description,
                    "outfit": draft.body.outfit,
                },
            },
            "source_format": _source_format(source),
        }
