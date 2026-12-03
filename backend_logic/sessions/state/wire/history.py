"""Schema35 grouped history and its whole-input undo snapshot (D-owned wire).

Keys per tests/session_state_fakes.py: history {compacted_through, inputs[{turn_number,
before, automatic_compaction_checkpoint_id, records}]}; `before` {scene,
turns_since_injected_event, bodies, moods, plugins, perspectives, dispositions,
narrative_tick, direction, durable_state, front_state, presence_edits, watcher}; record
{speaker, content, content_type, input_transformed, audience, audience_origin}.
`speaker` "Player" is refused (stable authorship); the checkpoint binding must be `c` +
ASCII digits or null (Source _automatic_compaction_binding). The watcher is grouped in
snapshots but flat (`watcher_*`) at the state top level.
"""

import re
from copy import deepcopy
from typing import Literal

from backend_logic.storage.files import JsonValue
from backend_logic.storage.wire import Fields, WireError, array, obj, string
from backend_logic.world.characters.contracts import ActorId

from ..extensions import PluginDocuments
from ..history import (
    AudienceOrigin,
    CompactionEntry,
    ContentType,
    HistoryRecord,
    InputHistory,
    InputRecord,
    PresenceEdit,
    UndoSnapshot,
    WatcherState,
)
from . import Wire
from .characters import decode_body, encode_body
from .direction import decode_direction, encode_direction
from .fronts import decode_front_state, encode_front_state
from .perspective import (
    decode_dispositions,
    decode_perspectives,
    encode_dispositions,
    encode_perspectives,
)
from .physical import decode_durable_state, encode_durable_state
from .scene import decode_scene, encode_scene

ENTRY = (
    "checkpoint_id",
    "parent_id",
    "trigger",
    "created_at",
    "cutoff_turn_number",
    "max_turn_number",
    "committed_revision",
)
PRESENCE = (
    "edit_id",
    "created_at",
    "origin",
    "before",
    "after",
    "committed_revision",
    "front_state_before",
    "front_state_after",
)
WATCHER = ("quiet_turns", "last_intervention_tick", "silence_spent")
SNAPSHOT = (
    "scene",
    "turns_since_injected_event",
    "bodies",
    "moods",
    "plugins",
    "perspectives",
    "dispositions",
    "narrative_tick",
    "direction",
    "durable_state",
    "front_state",
    "presence_edits",
    "watcher",
)
RECORD = ("speaker", "content", "content_type", "input_transformed", "audience", "audience_origin")
INPUT = ("turn_number", "before", "automatic_compaction_checkpoint_id", "records")
_CHECKPOINT_ID = re.compile(r"c[0-9]+\Z")


def _trigger(fields: Fields) -> Literal["manual", "automatic"]:
    match fields.string("trigger"):
        case "manual" | "automatic" as trigger:
            return trigger
    raise WireError(f"{fields.at('trigger')} must be manual or automatic")


def _presence(values: list[str]) -> list[ActorId | Literal["Player"]]:
    return ["Player" if item == "Player" else ActorId(item) for item in values]


def decode_plugins(value: JsonValue, path: str) -> PluginDocuments:
    # Opaque plugin namespaces; detached so no decoded state aliases the source document.
    return PluginDocuments({key: deepcopy(item) for key, item in obj(value, path).items()})


def encode_plugins(value: PluginDocuments) -> Wire:
    return {key: deepcopy(item) for key, item in value.by_plugin.items()}


def decode_compaction_entry(value: JsonValue, path: str) -> CompactionEntry:
    fields = Fields(value, path, ENTRY)
    return CompactionEntry(
        fields.string("checkpoint_id"),
        fields.optional_string("parent_id"),
        _trigger(fields),
        fields.string("created_at"),
        fields.integer("cutoff_turn_number"),
        fields.integer("max_turn_number"),
        fields.integer("committed_revision"),
    )


def encode_compaction_entry(value: CompactionEntry) -> Wire:
    return {
        "checkpoint_id": value.checkpoint_id,
        "parent_id": value.parent_id,
        "trigger": value.trigger,
        "created_at": value.created_at,
        "cutoff_turn_number": value.cutoff_turn_number,
        "max_turn_number": value.max_turn_number,
        "committed_revision": value.committed_revision,
    }


def decode_presence_edit(value: JsonValue, path: str) -> PresenceEdit:
    fields = Fields(value, path, PRESENCE)
    if fields.string("origin") != "human":
        raise WireError(f"{fields.at('origin')} must be human")
    return PresenceEdit(
        fields.string("edit_id"),
        fields.string("created_at"),
        "human",
        _presence(fields.strings("before")),
        _presence(fields.strings("after")),
        fields.integer("committed_revision"),
        decode_front_state(fields.value("front_state_before"), fields.at("front_state_before")),
        decode_front_state(fields.value("front_state_after"), fields.at("front_state_after")),
    )


def encode_presence_edit(value: PresenceEdit) -> Wire:
    return {
        "edit_id": value.edit_id,
        "created_at": value.created_at,
        "origin": value.origin,
        "before": list(value.before),
        "after": list(value.after),
        "committed_revision": value.committed_revision,
        "front_state_before": encode_front_state(value.front_state_before),
        "front_state_after": encode_front_state(value.front_state_after),
    }


def decode_presence_edits(value: JsonValue, path: str) -> list[PresenceEdit]:
    return [
        decode_presence_edit(item, f"{path}[{index}]")
        for index, item in enumerate(array(value, path))
    ]


def decode_watcher(value: JsonValue, path: str) -> WatcherState:
    fields = Fields(value, path, WATCHER)
    return WatcherState(
        fields.integer("quiet_turns"),
        fields.integer("last_intervention_tick"),
        fields.boolean("silence_spent"),
    )


def encode_watcher(value: WatcherState) -> Wire:
    return {
        "quiet_turns": value.quiet_turns,
        "last_intervention_tick": value.last_intervention_tick,
        "silence_spent": value.silence_spent,
    }


def _counter(fields: Fields, key: str) -> int:
    # Source _drive_counter: a nonnegative integer, bool refused.
    count = fields.integer(key)
    if count < 0:
        raise WireError(f"{fields.at(key)} must be nonnegative")
    return count


def decode_snapshot(value: JsonValue, path: str) -> UndoSnapshot:
    fields = Fields(value, path, SNAPSHOT)
    bodies = fields.obj("bodies")
    return UndoSnapshot(
        decode_scene(fields.value("scene"), fields.at("scene")),
        _counter(fields, "turns_since_injected_event"),
        {
            ActorId(key): decode_body(item, f"{fields.at('bodies')}.{key}")
            for key, item in bodies.items()
        },
        {
            ActorId(key): string(item, f"{fields.at('moods')}.{key}")
            for key, item in fields.obj("moods").items()
        },
        decode_plugins(fields.value("plugins"), fields.at("plugins")),
        decode_perspectives(fields.value("perspectives"), fields.at("perspectives")),
        decode_dispositions(fields.value("dispositions"), fields.at("dispositions")),
        fields.integer("narrative_tick"),
        decode_direction(fields.value("direction"), fields.at("direction")),
        decode_durable_state(fields.value("durable_state"), fields.at("durable_state")),
        decode_front_state(fields.value("front_state"), fields.at("front_state")),
        decode_presence_edits(fields.value("presence_edits"), fields.at("presence_edits")),
        decode_watcher(fields.value("watcher"), fields.at("watcher")),
    )


def encode_snapshot(value: UndoSnapshot) -> Wire:
    return {
        "scene": encode_scene(value.scene),
        "turns_since_injected_event": value.turns_since_injected_event,
        "bodies": {key: encode_body(item) for key, item in value.bodies.items()},
        "moods": {str(key): mood for key, mood in value.moods.items()},
        "plugins": encode_plugins(value.plugins),
        "perspectives": encode_perspectives(value.perspectives),
        "dispositions": encode_dispositions(value.dispositions),
        "narrative_tick": value.narrative_tick,
        "direction": encode_direction(value.direction),
        "durable_state": encode_durable_state(value.durable_state),
        "front_state": encode_front_state(value.front_state),
        "presence_edits": [encode_presence_edit(item) for item in value.presence_edits],
        "watcher": encode_watcher(value.watcher),
    }


def _content_type(fields: Fields) -> ContentType:
    match fields.string("content_type"):
        case "speech" | "thought" | "narration" | "action" as kind:
            return kind
    raise WireError(f"{fields.at('content_type')} must be a content type")


def _audience_origin(fields: Fields) -> AudienceOrigin:
    match fields.string("audience_origin"):
        case "whisper" | "zone" | "cluster" as origin:
            return origin
    raise WireError(f"{fields.at('audience_origin')} must be an audience origin")


def _record(value: JsonValue, path: str) -> HistoryRecord:
    fields = Fields(value, path, RECORD)
    speaker = fields.string("speaker")
    if speaker == "Player":
        raise WireError(f"{fields.at('speaker')} must be a stable historical author")
    audience = fields.value("audience")
    return HistoryRecord(
        "Narrator" if speaker == "Narrator" else ActorId(speaker),
        fields.string("content"),
        _content_type(fields),
        fields.boolean("input_transformed"),
        None if audience is None else [ActorId(item) for item in fields.strings("audience")],
        _audience_origin(fields),
    )


def _encode_record(value: HistoryRecord) -> Wire:
    return {
        "speaker": value.speaker,
        "content": value.content,
        "content_type": value.content_type,
        "input_transformed": value.input_transformed,
        "audience": None if value.audience is None else list(value.audience),
        "audience_origin": value.audience_origin,
    }


def _input(value: JsonValue, path: str) -> InputRecord:
    fields = Fields(value, path, INPUT)
    binding = fields.optional_string("automatic_compaction_checkpoint_id")
    if binding is not None and not _CHECKPOINT_ID.fullmatch(binding):
        raise WireError(
            f"{fields.at('automatic_compaction_checkpoint_id')} must be a checkpoint id"
        )
    return InputRecord(
        fields.integer("turn_number"),
        decode_snapshot(fields.value("before"), fields.at("before")),
        binding,
        [
            _record(item, f"{fields.at('records')}[{index}]")
            for index, item in enumerate(fields.array("records"))
        ],
    )


def decode_history(value: JsonValue, path: str) -> InputHistory:
    fields = Fields(value, path, ("compacted_through", "inputs"))
    history = InputHistory(
        fields.integer("compacted_through"),
        [
            _input(item, f"{fields.at('inputs')}[{index}]")
            for index, item in enumerate(fields.array("inputs"))
        ],
    )
    history.validate()
    return history


def encode_history(value: InputHistory) -> Wire:
    value.validate()
    return {
        "compacted_through": value.compacted_through,
        "inputs": [
            {
                "turn_number": item.turn_number,
                "before": encode_snapshot(item.before),
                "automatic_compaction_checkpoint_id": item.automatic_compaction_checkpoint_id,
                "records": [_encode_record(record) for record in item.records],
            }
            for item in value.inputs
        ],
    }
