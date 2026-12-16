"""The whole schema36 document codec against the finite authored fixture documents."""

import json
from copy import deepcopy

import pytest
from session_state_fakes import case

from backend_logic.sessions.state.wire.history import decode_history, encode_history
from backend_logic.sessions.state.wire.state import decode_state, encode_state
from backend_logic.storage.files import JsonValue
from backend_logic.storage.wire import WireError


def text(value: JsonValue) -> str:
    return json.dumps(value, ensure_ascii=False)


@pytest.mark.parametrize("revision", [0, 7])
def test_whole_document_round_trips_in_both_directions(revision: int) -> None:
    sample = case("doc", revision, "a private thought")
    assert decode_state(sample.document, "state") == sample.state
    assert text(encode_state(sample.state)) == text(sample.document)
    assert decode_history(encode_history(sample.state.history), "h") == sample.state.history


def mutated(change: str) -> JsonValue:
    document = deepcopy(case("doc", 1, "a private thought").document)
    history = document["history"]
    assert isinstance(history, dict) and isinstance(history["inputs"], list)
    first = history["inputs"][0]
    assert isinstance(first, dict) and isinstance(first["records"], list)
    record = first["records"][0]
    assert isinstance(record, dict)
    match change:
        case "version":
            document["schema_version"] = 35
        case "extra":
            document["unexpected"] = True
        case "missing":
            del document["story_summary"]
        case "revision":
            document["revision"] = "7"
        case "tick":
            document["narrative_tick"] = 3.0
        case "drive":
            document["turns_since_injected_event"] = -1
        case "player_author":
            record["speaker"] = "Player"
        case "binding":
            first["automatic_compaction_checkpoint_id"] = "x1"
        case "gap":
            first["turn_number"] = 2
        case "plugins":
            # Schema 36 removed the plugin_state member; it is not tolerated or defaulted.
            document["plugin_state"] = {}
        case "snapshot_plugins":
            before = first["before"]
            assert isinstance(before, dict)
            before["plugins"] = {}
    return document


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("version", "Unsupported session schema"),
        ("extra", "unknown"),
        ("missing", "story_summary is missing"),
        ("revision", "integer"),
        ("tick", "integer"),
        ("drive", "nonnegative"),
        ("player_author", "stable historical author"),
        ("binding", "checkpoint id"),
        ("gap", "contiguous"),
        ("plugins", "state has unknown fields"),
        ("snapshot_plugins", "unknown fields"),
    ],
)
def test_refusals_name_paths_without_values(change: str, message: str) -> None:
    with pytest.raises(ValueError, match=message) as caught:
        decode_state(mutated(change), "state")
    assert "a private thought" not in str(caught.value)


def test_encoder_refuses_an_unsupported_version() -> None:
    state = case("doc", 1, "x").state
    state.schema_version = 35
    with pytest.raises(WireError, match="Unsupported"):
        encode_state(state)
