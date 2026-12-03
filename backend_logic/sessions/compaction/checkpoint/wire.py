"""Checkpoint schema5 record codec: 15 keys in the Source field order (S18).

`before_history` uses the same history codec as the session document. Plugin deltas are
the only opaque JSON (plugin-owned values), detached on both sides. Shape only: metadata,
hashes and parent chain are checked by `checkpoint/admit`.
"""

from copy import deepcopy

from backend_logic.storage.files import JsonValue
from backend_logic.storage.wire import Fields, WireError

from ...state.wire import Wire
from ...state.wire.history import decode_history, encode_history
from .contracts import Checkpoint, PluginDelta

CHECKPOINT = (
    "schema_version",
    "checkpoint_id",
    "parent_id",
    "trigger",
    "created_at",
    "base_revision",
    "cutoff_turn_number",
    "max_turn_number",
    "before_history",
    "before_history_hash",
    "before_story_summary",
    "before_story_summary_hash",
    "after_history_hash",
    "after_story_summary_hash",
    "plugin_state_delta",
)
DELTA = ("path", "before_exists", "before", "after_exists", "after")


def _delta(value: JsonValue, path: str) -> PluginDelta:
    fields = Fields(value, path, DELTA)
    return PluginDelta(
        fields.string("path"),
        fields.boolean("before_exists"),
        deepcopy(fields.value("before")),
        fields.boolean("after_exists"),
        deepcopy(fields.value("after")),
    )


def decode_checkpoint(value: JsonValue, path: str) -> Checkpoint:
    fields = Fields(value, path, CHECKPOINT)
    match fields.string("trigger"):
        case "manual" | "automatic" as trigger:
            pass
        case _:
            raise WireError(f"{fields.at('trigger')} must be manual or automatic")
    return Checkpoint(
        fields.integer("schema_version"),
        fields.string("checkpoint_id"),
        fields.optional_string("parent_id"),
        trigger,
        fields.string("created_at"),
        fields.integer("base_revision"),
        fields.integer("cutoff_turn_number"),
        fields.integer("max_turn_number"),
        decode_history(fields.value("before_history"), fields.at("before_history")),
        fields.string("before_history_hash"),
        fields.string("before_story_summary"),
        fields.string("before_story_summary_hash"),
        fields.string("after_history_hash"),
        fields.string("after_story_summary_hash"),
        [
            _delta(item, f"{fields.at('plugin_state_delta')}[{index}]")
            for index, item in enumerate(fields.array("plugin_state_delta"))
        ],
    )


def encode_checkpoint(value: Checkpoint) -> Wire:
    return {
        "schema_version": value.schema_version,
        "checkpoint_id": value.checkpoint_id,
        "parent_id": value.parent_id,
        "trigger": value.trigger,
        "created_at": value.created_at,
        "base_revision": value.base_revision,
        "cutoff_turn_number": value.cutoff_turn_number,
        "max_turn_number": value.max_turn_number,
        "before_history": encode_history(value.before_history),
        "before_history_hash": value.before_history_hash,
        "before_story_summary": value.before_story_summary,
        "before_story_summary_hash": value.before_story_summary_hash,
        "after_history_hash": value.after_history_hash,
        "after_story_summary_hash": value.after_story_summary_hash,
        "plugin_state_delta": [
            {
                "path": item.path,
                "before_exists": item.before_exists,
                "before": deepcopy(item.before),
                "after_exists": item.after_exists,
                "after": deepcopy(item.after),
            }
            for item in value.plugin_state_delta
        ],
    }
