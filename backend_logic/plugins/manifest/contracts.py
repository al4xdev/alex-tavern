from dataclasses import dataclass
from typing import Literal

from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import JsonValue

type Permission = Literal[
    "state:read",
    "state:write",
    "model:call",
    "provider:register",
    "hooks:input",
    "hooks:output",
    "hooks:turn",
]

type HookName = Literal[
    "engine.input",
    "engine.output",
    "narrator.context",
    "narrator.schema",
    "narrator.call",
    "narrator.output",
    "narrator.result",
    "character.call",
    "character.output",
    "suggestions.output",
    "turn.before_commit",
    "turn.after_commit",
    "undo.before_commit",
    "undo.after_commit",
    "compaction.before_commit",
    "compaction.after_commit",
]

ALLOWED_PERMISSIONS: frozenset[str] = frozenset(
    {
        "state:read",
        "state:write",
        "model:call",
        "provider:register",
        "hooks:input",
        "hooks:output",
        "hooks:turn",
    }
)

ALLOWED_HOOKS: frozenset[str] = frozenset(
    {
        "engine.input",
        "engine.output",
        "narrator.context",
        "narrator.schema",
        "narrator.call",
        "narrator.output",
        "narrator.result",
        "character.call",
        "character.output",
        "suggestions.output",
        "turn.before_commit",
        "turn.after_commit",
        "undo.before_commit",
        "undo.after_commit",
        "compaction.before_commit",
        "compaction.after_commit",
    }
)


class ManifestError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(f"Invalid plugin manifest: {code}")
        self.code = code


@dataclass(frozen=True, repr=False)
class SemVer:
    major: int
    minor: int
    patch: int

    def as_tuple(self) -> tuple[int, int, int]:
        return (self.major, self.minor, self.patch)


@dataclass(frozen=True, repr=False)
class PluginManifest:
    plugin_id: PluginId
    name: str
    version: SemVer
    api_version: Literal[2]
    sha256: str
    entrypoint: str | None
    dependencies: dict[PluginId, str]
    permissions: tuple[Permission, ...]
    hooks: tuple[HookName, ...]
    providers: tuple[str, ...]


@dataclass(frozen=True, repr=False)
class Input:
    document: JsonValue
