from dataclasses import dataclass
from typing import Literal

from backend_logic.storage.files import JsonValue

from .contracts import AutoEventPolicy, AutonomousBeatLimit, CompactionPolicy, StoryDirection


@dataclass
class Container:
    input: JsonValue = None
    document: dict[str, JsonValue] | None = None
    schema_admitted: Literal[True] | None = None
    language: str | None = None
    compaction: CompactionPolicy | None = None
    auto_events: AutoEventPolicy | None = None
    autonomous_limit: AutonomousBeatLimit | None = None
    direction: StoryDirection | None = None
