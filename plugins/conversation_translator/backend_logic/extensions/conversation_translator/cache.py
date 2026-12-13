"""The per-session translation store in this plugin's storage space.

`sessions/<session id>/translations.json` =
`{"contract_version": 2, "entries": {<digest>: <entry>}}`. The digest covers the contract
version, both languages, the viewer and the exact source text, so a changed viewer, text
or contract needs a new translation. The viewer only enters the digest: it is never
stored in an entry, a prompt or a translated text.
"""

import hashlib
import json
from dataclasses import dataclass

from backend_logic.plugins.space import run as space
from backend_logic.sessions.state.contracts import SessionId
from backend_logic.storage.files import JsonValue
from backend_logic.world.characters.contracts import ActorId

from .contracts import CONTRACT_VERSION, PLUGIN_ID, Boundary, Language

_LANGUAGES: dict[str, Language] = {"Portuguese": "Portuguese", "English": "English"}
_BOUNDARIES: dict[str, Boundary] = {
    "turn-input": "turn-input",
    "turn": "turn",
    "history": "history",
    "state": "state",
    "suggestions": "suggestions",
    "opening-suggestions": "opening-suggestions",
}
_ENTRY_KEYS = {
    "source",
    "translated",
    "source_language",
    "target_language",
    "boundary",
    "operation_id",
    "turn_number",
}


@dataclass(frozen=True, repr=False)
class Entry:
    source: str
    translated: str
    source_language: Language
    target_language: Language
    boundary: Boundary
    operation_id: str | None
    turn_number: int | None


def digest(text: str, source: Language, target: Language, viewer: ActorId) -> str:
    value: list[JsonValue] = [CONTRACT_VERSION, source, target, viewer, text]
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


def _relative(session_id: SessionId) -> str:
    return f"sessions/{session_id}/translations.json"


def _string(value: JsonValue, where: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"Translation store {where} must be a string")
    return value


def _decode_entry(value: JsonValue, where: str) -> Entry:
    if not isinstance(value, dict) or set(value) != _ENTRY_KEYS:
        raise ValueError(f"Translation store {where} has invalid keys")
    source_language = _LANGUAGES.get(_string(value["source_language"], where))
    target_language = _LANGUAGES.get(_string(value["target_language"], where))
    boundary = _BOUNDARIES.get(_string(value["boundary"], where))
    if source_language is None or target_language is None or boundary is None:
        raise ValueError(f"Translation store {where} names an unknown language or boundary")
    operation_id = value["operation_id"]
    if operation_id is not None and not isinstance(operation_id, str):
        raise ValueError(f"Translation store {where} operation_id must be a string or null")
    turn_number = value["turn_number"]
    if turn_number is not None and (type(turn_number) is not int or turn_number <= 0):
        raise ValueError(f"Translation store {where} turn_number must be positive or null")
    return Entry(
        _string(value["source"], where),
        _string(value["translated"], where),
        source_language,
        target_language,
        boundary,
        operation_id,
        turn_number,
    )


def _encode_entry(entry: Entry) -> JsonValue:
    return {
        "source": entry.source,
        "translated": entry.translated,
        "source_language": entry.source_language,
        "target_language": entry.target_language,
        "boundary": entry.boundary,
        "operation_id": entry.operation_id,
        "turn_number": entry.turn_number,
    }


def _read_unlocked(session_id: SessionId) -> dict[str, Entry]:
    try:
        document = space.run(PLUGIN_ID).storage().read_json(_relative(session_id))
    except FileNotFoundError:
        return {}
    if not isinstance(document, dict) or set(document) != {"contract_version", "entries"}:
        raise ValueError("Translation store has invalid keys")
    if document["contract_version"] != CONTRACT_VERSION:
        raise ValueError("Unsupported translation storage contract")
    entries = document["entries"]
    if not isinstance(entries, dict):
        raise ValueError("Translation store entries must be an object")
    return {key: _decode_entry(value, f"entry {key}") for key, value in entries.items()}


def read(session_id: SessionId) -> dict[str, Entry]:
    """Every stored entry of the session; an absent store is empty, a corrupt one refused."""
    with space.run(PLUGIN_ID).lock():
        return _read_unlocked(session_id)


def merge(session_id: SessionId, added: dict[str, Entry]) -> int:
    """Add `added` to what is stored now and publish atomically; returns the total count.

    Re-read under this plugin's lock, so a concurrent writer of another operation is never
    lost. Nothing awaits while the lock is held.
    """
    with space.run(PLUGIN_ID).lock():
        entries = _read_unlocked(session_id)
        entries.update(added)
        encoded: dict[str, JsonValue] = {
            key: _encode_entry(entry) for key, entry in entries.items()
        }
        space.run(PLUGIN_ID).storage().write_json(
            _relative(session_id), {"contract_version": CONTRACT_VERSION, "entries": encoded}
        )
        return len(entries)


def event(details: dict[str, JsonValue]) -> None:
    space.run(PLUGIN_ID).event("translations_saved", details)
