"""Checkpoint schema6 record codec: the Source field order (S18) minus the Source
`plugin_state_delta`, removed with session schema36.

`before_history` uses the same history codec as the session document. Shape only:
metadata, hashes and parent chain are checked by `checkpoint/admit`.
"""

from backend_logic.storage.files import JsonValue
from backend_logic.storage.wire import Fields, WireError

from ...state.wire import Wire
from ...state.wire.history import decode_history, encode_history
from .contracts import Checkpoint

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
    }
