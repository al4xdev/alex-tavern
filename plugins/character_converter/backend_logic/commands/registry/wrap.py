"""dev.alex-tavern.character-converter: contributes `/convert-character` to the command seam.

The handler reads only its own submission: the detached session state the core passes in
`CommandContext` is never used, so no session text, internal id or controlled-character
knowledge can reach the conversion prompt.
"""

from typing import Protocol

from backend_logic.extensions.character_converter.convert import run as converting

from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import JsonValue

from ..contracts import (
    Command,
    CommandContext,
    CommandName,
    CommandRequest,
    Descriptor,
    FileInput,
    LocalizedTerms,
    LocalizedText,
    ResultKind,
    TextareaInput,
    TextInput,
)


class Run(Protocol):
    def __call__(self) -> tuple[Command, ...]: ...


def wrap(original_run: Run) -> Run:
    def run() -> tuple[Command, ...]:
        plugin_id = PluginId("dev.alex-tavern.character-converter")

        async def convert(request: CommandRequest, context: CommandContext) -> dict[str, JsonValue]:
            del context
            return await converting.run(request, plugin_id=plugin_id)

        descriptor = Descriptor(
            CommandName("convert-character"),
            LocalizedText("Convert character", "Converter personagem"),
            LocalizedText(
                "Turn text or an open Character Card PNG/JSON into an editable preset draft.",
                "Transforme texto ou um Character Card PNG/JSON aberto em um rascunho editável.",
            ),
            "🪄",
            LocalizedTerms(("character",), ("personagem",)),
            LocalizedTerms(
                ("converter", "preset", "character card"),
                ("converter", "preset", "ficha de personagem"),
            ),
            (
                TextInput(
                    "preset-name",
                    True,
                    LocalizedText("Preset name", "Nome do preset"),
                    LocalizedText(
                        "Lowercase letters, numbers, and hyphens, for example lyra-nightfall.",
                        "Letras minúsculas, números e hífens, por exemplo lyra-nightfall.",
                    ),
                ),
                TextareaInput(
                    "source-text",
                    False,
                    LocalizedText("Character description", "Descrição do personagem"),
                    LocalizedText(
                        "Paste a description here, or choose one file below. Do not use both.",
                        "Cole uma descrição aqui ou escolha um arquivo abaixo. Não use os dois.",
                    ),
                ),
                FileInput(
                    "source-file",
                    False,
                    LocalizedText("Character Card file", "Arquivo Character Card"),
                    LocalizedText(
                        "Open Character Card V1/V2/V3 PNG or JSON, up to 10 MiB.",
                        "Character Card aberto V1/V2/V3 em PNG ou JSON, até 10 MiB.",
                    ),
                    (".png", ".json", "image/png", "application/json"),
                    10 * 1024 * 1024,
                ),
            ),
            # Rendered by the core frontend, which opens the draft in the preset editor.
            ResultKind("core/character-preset-draft"),
        )
        return (
            *original_run(),
            Command(plugin_id, "Character Converter", "2.0.0", descriptor, convert),
        )

    return run
