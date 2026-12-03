from dataclasses import dataclass
from typing import Literal

from backend_logic.plugins.contracts import PluginId

JOURNAL_PATH = "plugins/events.jsonl"

type PluginEventKind = Literal[
    "loaded",
    "setup_failed",
    "crashed",
    "disabled_for_boot",
    "unloaded",
    "input_filter_failed",
    "output_filter_failed",
]


@dataclass(frozen=True, repr=False)
class PluginEvent:
    timestamp: str
    plugin_id: PluginId
    kind: PluginEventKind
    hook: str | None = None
    error_type: str | None = None
    detail: str = ""


@dataclass(frozen=True, repr=False)
class AppendInput:
    event: PluginEvent


@dataclass(frozen=True, repr=False)
class ReadInput:
    plugin_id: PluginId | None = None
    limit: int = 200


type Input = AppendInput | ReadInput


@dataclass(frozen=True, repr=False)
class Output:
    events: tuple[PluginEvent, ...]
