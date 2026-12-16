from dataclasses import dataclass

from backend_logic.plugins.store.contracts import Applied


@dataclass(frozen=True)
class Deactivated:
    """`changed` is False when the plugin had no activation pointer."""

    changed: bool
    applied: Applied
