"""The command contract shared by plugins (producers) and the core (catalog, execution).

Source: `src/plugins/commands.py` (schema-v2 descriptor, reserved names, request
validation, `CommandError`) and `Runner.execute_command` (runner.py 784-862). The descriptor
is a typed record instead of a JSON document; its value rules (identifier grammar, non-empty
translations, alias namespace) are still runtime admission in `catalog`.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal, NewType, Protocol

from backend_logic.plugins.contracts import PluginId
from backend_logic.sessions.state.contracts import SessionId, SessionState
from backend_logic.storage.files import JsonValue

# Lowercase kebab-case, 1..64 characters (`^[a-z][a-z0-9-]{0,62}[a-z0-9]$|^[a-z]$`).
CommandName = NewType("CommandName", str)
# Namespaced renderer identity: `core/<kind>` or `<plugin-id>/<kind>`.
ResultKind = NewType("ResultKind", str)

# The core owns these names and their localized aliases even though their actions execute in
# the browser; reserving them keeps the combined slash namespace honest (source
# BUILTIN_COMMAND_NAMES).
RESERVED_NAMES = frozenset(
    {
        "help",
        "ajuda",
        "plugins",
        "settings",
        "configuracoes",
        "sessions",
        "sessoes",
        "new",
        "novo",
        "suggest",
        "sugestao",
        "hint",
        "dica",
        "undo",
        "desfazer",
        "skip",
        "pular",
        "compact",
        "compactar",
        "restore",
        "restaurar",
    }
)


@dataclass(frozen=True)
class LocalizedText:
    """Exactly the two product locales; both translations are non-empty."""

    en: str
    pt_br: str


@dataclass(frozen=True)
class LocalizedTerms:
    """Per-locale term lists (aliases or search keywords), without duplicates per locale."""

    en: tuple[str, ...]
    pt_br: tuple[str, ...]


@dataclass(frozen=True)
class TextInput:
    name: str
    required: bool
    label: LocalizedText
    hint: LocalizedText
    type: Literal["text"] = field(default="text", init=False)


@dataclass(frozen=True)
class TextareaInput:
    name: str
    required: bool
    label: LocalizedText
    hint: LocalizedText
    type: Literal["textarea"] = field(default="textarea", init=False)


@dataclass(frozen=True)
class FileInput:
    """`accept` lists browser file-picker filters (media types or extensions)."""

    name: str
    required: bool
    label: LocalizedText
    hint: LocalizedText
    accept: tuple[str, ...]
    max_bytes: int
    type: Literal["file"] = field(default="file", init=False)


type InputField = TextInput | TextareaInput | FileInput


@dataclass(frozen=True)
class Descriptor:
    """The browser-facing description of one command (schema v2)."""

    name: CommandName
    title: LocalizedText
    summary: LocalizedText
    # Non-empty, at most 32 characters (an icon name or a short glyph).
    icon: str
    aliases: LocalizedTerms
    keywords: LocalizedTerms
    inputs: tuple[InputField, ...]
    result_kind: ResultKind


@dataclass(frozen=True)
class CommandFile:
    """One admitted file input: base64 already decoded and within `max_bytes`."""

    name: str
    media_type: str
    data: bytes = field(repr=False)


@dataclass(frozen=True)
class CommandRequest:
    """Admitted command input.

    `values` has one entry per text/textarea input, stripped (`""` when not submitted);
    `files` has one entry per submitted file input. Nothing outside the descriptor.
    """

    values: Mapping[str, str] = field(repr=False)
    files: Mapping[str, CommandFile] = field(repr=False)


@dataclass(frozen=True, repr=False)
class CommandContext:
    """What the core knows about the operation the command runs in.

    `state` is a detached copy of the canonical session (private sheets and thoughts
    included): nothing a handler changes in it is saved, and a command can never advance
    history, revision or narrative state. Handlers that build model context from it bind
    the same privacy rules as core roles (no internal ids, no controlled-character marker,
    private thought only for its author).
    """

    session_id: SessionId
    turn_number: int
    operation_id: str
    state: SessionState


class Handler(Protocol):
    """Run one admitted request; return a JSON object rendered by `result_kind`.

    Raise `CommandError` for a failure the client may see verbatim.
    """

    async def __call__(
        self, request: CommandRequest, context: CommandContext
    ) -> dict[str, JsonValue]: ...


@dataclass(frozen=True)
class Command:
    """One command contributed through the registry seam by the plugin it names."""

    plugin_id: PluginId
    plugin_name: str
    plugin_version: str
    descriptor: Descriptor
    handler: Handler = field(compare=False)


class CommandError(ValueError):
    """A safe command failure that is returned to the client as `{code, message, field}`."""

    def __init__(self, code: str, message: str, *, field: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.field = field
