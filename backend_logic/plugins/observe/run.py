from pathlib import Path

from backend_logic.plugins.journal.sink import JournalSink
from backend_logic.plugins.store import request
from backend_logic.plugins.store.contracts import StoreError
from backend_logic.storage.files import JsonValue

from .contracts import Input


def run(initial: Input, *, data_root: Path) -> None:
    """Journal a frontend `permission_access` event; details are redacted by the journal.

    A missing `permission` is recorded as `frontend.unknown`, as in the original.
    """
    plugin_id = request.plugin_id(initial.plugin_id)
    if not isinstance(initial.document, dict):
        raise StoreError("Observation must be a JSON object")
    details: dict[str, JsonValue] = dict(initial.document)
    permission = details.pop("permission", "frontend.unknown")
    JournalSink(data_root).event(
        plugin_id, "permission_access", {"permission": permission, **details}
    )
