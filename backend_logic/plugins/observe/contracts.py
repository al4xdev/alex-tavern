from dataclasses import dataclass

from backend_logic.storage.files import JsonValue


@dataclass(frozen=True)
class Input:
    """A frontend plugin's access report: `{permission, ...details}` from the browser."""

    plugin_id: str
    document: JsonValue
