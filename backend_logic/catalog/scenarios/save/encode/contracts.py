"""Serialized authored fields produced for this save operation."""

from dataclasses import dataclass

from backend_logic.storage.files import JsonValue


@dataclass
class Output:
    document: dict[str, JsonValue]
