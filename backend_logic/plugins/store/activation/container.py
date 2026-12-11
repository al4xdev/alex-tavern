from dataclasses import dataclass

from backend_logic.plugins.boot.pointers.contracts import ActivePointer
from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.environment.contracts import EnvironmentReport
from backend_logic.plugins.store.contracts import Change
from backend_logic.storage.files import JsonValue


@dataclass(repr=False)
class Container:
    input: Change | None = None
    previous: tuple[ActivePointer, ...] | None = None
    # Raw pointer files of every touched id before the change (None: no file), for rollback.
    files_before: dict[PluginId, bytes | None] | None = None
    configs_before: dict[PluginId, dict[str, JsonValue]] | None = None
    current: tuple[ActivePointer, ...] | None = None
    removed: tuple[PluginId, ...] | None = None
    environment: EnvironmentReport | None = None
    pointers_written: bool = False
    configs_written: bool = False
    journaled: bool = False
