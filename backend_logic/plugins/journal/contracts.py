"""Journal records keep the original wire shape `{ts, event, plugin_id, details}`.

Event names are an open vocabulary: plugins journal their own (`model.call`, ...) next to
the platform's (`loaded`, `disabled_for_boot`, `crashed`, `boot_blame`,
`permission_access`). Details are redacted before they are written, never on read.

The journal is `<data root>/plugins/events.jsonl`, append-only. One process-local lock
(`journal/lock.py`) serializes appends and reads under the supported single-process
deployment; another process appending concurrently is out of scope.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from backend_logic.plugins.contracts import PluginId
from backend_logic.storage.files import JsonValue

JOURNAL_PATH = "plugins/events.jsonl"


@dataclass(frozen=True)
class PluginEvent:
    ts: str
    event: str
    plugin_id: PluginId
    details: Mapping[str, JsonValue]


@dataclass(frozen=True)
class AppendInput:
    """`details` are raw: append redacts them; callers never pre-redact."""

    plugin_id: PluginId
    event: str
    details: Mapping[str, JsonValue]


@dataclass(frozen=True)
class ReadInput:
    """The newest `limit` events, oldest first, optionally of one plugin.

    `limit <= 0` reads nothing, as in the original journal.
    """

    plugin_id: PluginId | None
    limit: int


@dataclass(frozen=True)
class Output:
    events: tuple[PluginEvent, ...]
