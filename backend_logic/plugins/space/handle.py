from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from pathlib import Path

from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import FileStore, JsonValue

from .host import SpaceHost


class PluginSpace:
    """One plugin's data: `plugins/storage/<id>/`, `plugins/config/<id>.json`, its events.

    Config is one JSON object, absent until first written (read as `{}`). Writes are atomic
    (same-directory temporary file, fsync, rename) through the storage mechanism and are
    journaled as `permission_access` (`config.write`); reads are not journaled, so a wrapper
    reading its settings on every call does not flood the journal. Permissions document
    access for review; nothing here enforces them.
    """

    def __init__(self, host: SpaceHost, plugin_id: PluginId) -> None:
        self._host = host
        self.plugin_id = plugin_id

    def lock(self) -> AbstractContextManager[bool]:
        """Hold across a read-modify-write of this plugin's storage or config."""
        return self._host.lock(self.plugin_id)

    def storage_root(self) -> Path:
        """Created on first use with mode 0700; the directory belongs to this plugin only."""
        root = self._host.setup.data_root
        path = FileStore(root).path(f"plugins/storage/{self.plugin_id}")
        with self.lock():
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.mkdir(mode=0o700, exist_ok=True)
        return path

    def storage(self) -> FileStore:
        """Confined relative reads and atomic writes inside `storage_root()`."""
        return FileStore(self.storage_root())

    def read_config(self) -> dict[str, JsonValue]:
        with self.lock():
            try:
                value = FileStore(self._host.setup.data_root).read_json(self._config_path())
            except FileNotFoundError:
                return {}
        if not isinstance(value, dict):
            raise ValueError(f"plugin config of {self.plugin_id} must be a JSON object")
        return value

    def write_config(self, value: Mapping[str, JsonValue]) -> None:
        document: dict[str, JsonValue] = dict(value)
        with self.lock():
            FileStore(self._host.setup.data_root).write_json(self._config_path(), document)
        self.event("permission_access", {"permission": "config.write"})

    def update_config(
        self, change: Callable[[dict[str, JsonValue]], Mapping[str, JsonValue]]
    ) -> dict[str, JsonValue]:
        """Read, change and write under the plugin lock; returns what was written."""
        with self.lock():
            updated: dict[str, JsonValue] = dict(change(self.read_config()))
            self.write_config(updated)
        return updated

    def event(self, name: str, details: Mapping[str, JsonValue]) -> None:
        """Journal an event of this plugin; details are redacted before writing."""
        self._host.journal.event(self.plugin_id, name, details)

    def _config_path(self) -> str:
        return f"plugins/config/{self.plugin_id}.json"
