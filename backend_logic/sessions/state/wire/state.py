"""The whole schema35 session document, keys in the Source GameState field order.

Top-level keys (tests/session_state_fakes.py): session_id, characters, player, scene,
history, created_at, narrator_directives, story_summary, revision, plugin_state,
compaction_stack, character_preset_ids, scenario_source_id, presence_edit_stack,
character_perspectives, turns_since_injected_event, roteiro, narrative_tick,
watcher_quiet_turns, watcher_last_intervention_tick, watcher_silence_spent, dispositions,
durable_state, front_state, schema_version.

Divergences (S20 case 5): unknown top-level keys are refused (the Source ignored them),
`revision`/`narrative_tick` must be JSON integers (no `int()`), `plugin_state` must be an
object of plugin namespaces (the Source deep-copied any value). The schema version is
checked first, so an incompatible document never reaches field decoding.
"""

from backend_logic.catalog.presets.contracts import PresetName
from backend_logic.storage.files import JsonValue
from backend_logic.storage.wire import Fields, WireError, obj
from backend_logic.world.characters.contracts import ActorId

from ..contracts import SessionId, SessionState
from ..history import WatcherState
from ..schema import SESSION_SCHEMA_VERSION
from . import Wire
from .characters import decode_characters, decode_control, encode_characters, encode_control
from .direction import decode_direction, encode_direction
from .fronts import decode_front_state, encode_front_state
from .history import (
    decode_compaction_entry,
    decode_history,
    decode_plugins,
    decode_presence_edits,
    encode_compaction_entry,
    encode_history,
    encode_plugins,
    encode_presence_edit,
)
from .perspective import (
    decode_dispositions,
    decode_perspectives,
    encode_dispositions,
    encode_perspectives,
)
from .physical import decode_durable_state, encode_durable_state
from .scene import decode_scene, encode_scene

STATE = (
    "session_id",
    "characters",
    "player",
    "scene",
    "history",
    "created_at",
    "narrator_directives",
    "story_summary",
    "revision",
    "plugin_state",
    "compaction_stack",
    "character_preset_ids",
    "scenario_source_id",
    "presence_edit_stack",
    "character_perspectives",
    "turns_since_injected_event",
    "roteiro",
    "narrative_tick",
    "watcher_quiet_turns",
    "watcher_last_intervention_tick",
    "watcher_silence_spent",
    "dispositions",
    "durable_state",
    "front_state",
    "schema_version",
)


def decode_state(value: JsonValue, path: str) -> SessionState:
    version = obj(value, path).get("schema_version")
    if type(version) is not int or version != SESSION_SCHEMA_VERSION:
        raise WireError("Unsupported session schema")
    fields = Fields(value, path, STATE)
    turns = fields.integer("turns_since_injected_event")
    if turns < 0:
        raise WireError(f"{fields.at('turns_since_injected_event')} must be nonnegative")
    return SessionState(
        session_id=SessionId(fields.string("session_id")),
        characters=decode_characters(fields.value("characters"), fields.at("characters")),
        control=decode_control(fields.value("player"), fields.at("player")),
        scene=decode_scene(fields.value("scene"), fields.at("scene")),
        history=decode_history(fields.value("history"), fields.at("history")),
        created_at=fields.string("created_at"),
        narrator_directives=fields.string("narrator_directives"),
        story_summary=fields.string("story_summary"),
        revision=fields.integer("revision"),
        plugin_state=decode_plugins(fields.value("plugin_state"), fields.at("plugin_state")),
        compaction_stack=[
            decode_compaction_entry(item, f"{fields.at('compaction_stack')}[{index}]")
            for index, item in enumerate(fields.array("compaction_stack"))
        ],
        character_preset_ids={
            ActorId(key): PresetName(name)
            for key, name in fields.string_map("character_preset_ids").items()
        },
        scenario_source_id=fields.string("scenario_source_id"),
        presence_edit_stack=decode_presence_edits(
            fields.value("presence_edit_stack"), fields.at("presence_edit_stack")
        ),
        character_perspectives=decode_perspectives(
            fields.value("character_perspectives"), fields.at("character_perspectives")
        ),
        turns_since_injected_event=turns,
        direction=decode_direction(fields.value("roteiro"), fields.at("roteiro")),
        narrative_tick=fields.integer("narrative_tick"),
        watcher=WatcherState(
            fields.integer("watcher_quiet_turns"),
            fields.integer("watcher_last_intervention_tick"),
            fields.boolean("watcher_silence_spent"),
        ),
        dispositions=decode_dispositions(fields.value("dispositions"), fields.at("dispositions")),
        durable_state=decode_durable_state(
            fields.value("durable_state"), fields.at("durable_state")
        ),
        front_state=decode_front_state(fields.value("front_state"), fields.at("front_state")),
        schema_version=version,
    )


def encode_state(value: SessionState) -> Wire:
    if type(value.schema_version) is not int or value.schema_version != SESSION_SCHEMA_VERSION:
        raise WireError("Unsupported session schema")
    return {
        "session_id": value.session_id,
        "characters": encode_characters(value.characters),
        "player": encode_control(value.control),
        "scene": encode_scene(value.scene),
        "history": encode_history(value.history),
        "created_at": value.created_at,
        "narrator_directives": value.narrator_directives,
        "story_summary": value.story_summary,
        "revision": value.revision,
        "plugin_state": encode_plugins(value.plugin_state),
        "compaction_stack": [encode_compaction_entry(item) for item in value.compaction_stack],
        "character_preset_ids": {
            str(key): name for key, name in value.character_preset_ids.items()
        },
        "scenario_source_id": value.scenario_source_id,
        "presence_edit_stack": [encode_presence_edit(item) for item in value.presence_edit_stack],
        "character_perspectives": encode_perspectives(value.character_perspectives),
        "turns_since_injected_event": value.turns_since_injected_event,
        "roteiro": encode_direction(value.direction),
        "narrative_tick": value.narrative_tick,
        "watcher_quiet_turns": value.watcher.quiet_turns,
        "watcher_last_intervention_tick": value.watcher.last_intervention_tick,
        "watcher_silence_spent": value.watcher.silence_spent,
        "dispositions": encode_dispositions(value.dispositions),
        "durable_state": encode_durable_state(value.durable_state),
        "front_state": encode_front_state(value.front_state),
        "schema_version": value.schema_version,
    }
