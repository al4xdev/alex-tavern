from collections.abc import Mapping
from pathlib import Path

from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import JsonValue

from .append.run import run as append
from .contracts import AppendInput


class JournalSink:
    """The platform's EventSink over `<data_root>/plugins/events.jsonl`.

    Structurally implements `backend_logic.plugins.inject.contracts.EventSink`. A failed
    append raises; callers that must not fail on evidence (the wrapper guard) contain it.
    """

    def __init__(self, data_root: Path) -> None:
        if not data_root.is_absolute():
            raise ValueError("the journal requires an absolute data root")
        self._data_root = data_root

    @property
    def data_root(self) -> Path:
        return self._data_root

    def event(self, plugin_id: PluginId, name: str, details: Mapping[str, JsonValue]) -> None:
        append(
            AppendInput(plugin_id=plugin_id, event=name, details=details), data_root=self._data_root
        )
