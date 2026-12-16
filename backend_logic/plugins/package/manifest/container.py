from dataclasses import dataclass

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.package.contracts import (
    BooleanSetting,
    FrontendEntry,
    Injection,
    Namespace,
    OrderHints,
    Permission,
    Requirement,
)
from backend_logic.plugins.package.version import SemVer
from backend_logic.storage.files import JsonValue


@dataclass
class Container:
    input: JsonValue | None = None
    document: dict[str, JsonValue] | None = None
    plugin_id: PluginId | None = None
    namespace: Namespace | None = None
    name: str | None = None
    description: str | None = None
    license: str | None = None
    version: SemVer | None = None
    authors: tuple[str, ...] | None = None
    requires: tuple[Requirement, ...] | None = None
    order: OrderHints | None = None
    permissions: tuple[Permission, ...] | None = None
    injections: tuple[Injection, ...] | None = None
    settings: tuple[BooleanSetting, ...] | None = None
    # `frontend` may legitimately be None, so its decoding is tracked separately.
    frontend: FrontendEntry | None = None
    frontend_decoded: bool = False
    python_dependencies: tuple[str, ...] | None = None
