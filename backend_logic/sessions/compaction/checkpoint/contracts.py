"""Checkpoint schema5 retains grouped history under current identity visibility rules."""

from dataclasses import dataclass
from typing import Literal

from backend_logic.storage.files import JsonValue

from ...state.history import InputHistory


@dataclass(frozen=True, repr=False)
class PluginDelta:
    # JSON is confined to opaque external plugin-owned values, not core snapshots.
    path: str
    before_exists: bool
    before: JsonValue
    after_exists: bool
    after: JsonValue


@dataclass(frozen=True, repr=False)
class Checkpoint:
    schema_version: int
    checkpoint_id: str
    parent_id: str | None
    trigger: Literal["manual", "automatic"]
    created_at: str
    base_revision: int
    cutoff_turn_number: int
    max_turn_number: int
    before_history: InputHistory
    before_history_hash: str
    before_story_summary: str
    before_story_summary_hash: str
    after_history_hash: str
    after_story_summary_hash: str
    plugin_state_delta: list[PluginDelta]
