"""Exact decoding/encoding of the blame record, shared by its reader and its writer."""

from backend_logic.plugins.boot.pointers.contracts import ActivationFingerprint
from backend_logic.plugins.contracts import PluginId, parse_plugin_id
from backend_logic.storage.files import JsonValue

from .contracts import BlameEntry, BlameRecord


def decode(document: JsonValue) -> BlameRecord | None:
    """None when the document is not an exact blame record (treated as no blame)."""
    if not isinstance(document, dict) or set(document) != {"fingerprint", "blamed"}:
        return None
    fingerprint = document["fingerprint"]
    raw_blamed = document["blamed"]
    if not isinstance(fingerprint, str) or not isinstance(raw_blamed, dict):
        return None
    blamed: dict[PluginId, BlameEntry] = {}
    for key, raw in raw_blamed.items():
        plugin_id = parse_plugin_id(key)
        if plugin_id is None or not isinstance(raw, dict):
            return None
        if set(raw) != {"module", "error_type", "location", "message"}:
            return None
        module, error_type, location, message = (
            raw["module"],
            raw["error_type"],
            raw["location"],
            raw["message"],
        )
        if not isinstance(module, str) or not isinstance(error_type, str):
            return None
        if not isinstance(message, str) or not (location is None or isinstance(location, str)):
            return None
        blamed[plugin_id] = BlameEntry(module, error_type, location, message)
    return BlameRecord(ActivationFingerprint(fingerprint), blamed)


def encode(record: BlameRecord) -> JsonValue:
    blamed: dict[str, JsonValue] = {
        plugin_id: {
            "module": entry.module,
            "error_type": entry.error_type,
            "location": entry.location,
            "message": entry.message,
        }
        for plugin_id, entry in sorted(record.blamed.items())
    }
    return {"fingerprint": record.fingerprint, "blamed": blamed}
