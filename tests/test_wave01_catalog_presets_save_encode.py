"""Exercise the production preset encoder without runtime, filesystem, or source imports."""

import base64
import hashlib
from copy import deepcopy
from datetime import UTC, datetime

import pytest

from backend_logic.catalog.characters.contracts import (
    BodyDefinition,
    CharacterDefinition,
    MindDefinition,
)
from backend_logic.catalog.presets.contracts import PresetName, PresetRecord, StoredAvatar
from backend_logic.catalog.presets.save.encode.pipeline import Pipe
from backend_logic.catalog.presets.save.encode.run import run
from backend_logic.storage.files import JsonValue


def record() -> PresetRecord:
    return PresetRecord(
        schema_version=1,
        preset_name=PresetName("ines-2"),
        character=CharacterDefinition(
            MindDefinition(" Inês ", "Curious\npatient", ["A private prior", "雪"], "hopeful"),
            BodyDefinition("Inês", "Dark curls", "Green coat"),
        ),
        avatar=None,
        revision=7,
        created_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
        updated_at=datetime(2026, 2, 3, 4, 5, 6, 123456, tzinfo=UTC),
    )


def test_complete_schema1_document_matches_source_fields() -> None:
    initial = record()
    before = deepcopy(initial)
    expected: dict[str, JsonValue] = {
        "schema_version": 1,
        "preset_name": "ines-2",
        "character": {
            "mind": {
                "name": " Inês ",
                "personality": "Curious\npatient",
                "knowledge": ["A private prior", "雪"],
                "current_mood": "hopeful",
            },
            "body": {
                "name": "Inês",
                "physical_description": "Dark curls",
                "outfit": "Green coat",
            },
        },
        "avatar": None,
        "revision": 7,
        "created_at": "2026-01-02T03:04:05+00:00",
        "updated_at": "2026-02-03T04:05:06.123456+00:00",
    }
    assert run(initial) == expected
    assert initial == before


def test_avatar_encodes_bytes_and_retains_admitted_metadata() -> None:
    # A synthetic 256x256 VP8X header, not a claim of pixel decoding.
    payload = b"\x00" * 4 + (255).to_bytes(3, "little") * 2
    chunk = b"VP8X" + len(payload).to_bytes(4, "little") + payload
    data = b"RIFF" + (4 + len(chunk)).to_bytes(4, "little") + b"WEBP" + chunk
    initial = record()
    initial.avatar = StoredAvatar("image/webp", data, hashlib.sha256(data).hexdigest(), len(data))
    document = run(initial)
    avatar = document["avatar"]
    assert isinstance(avatar, dict)
    assert avatar == {
        "media_type": "image/webp",
        "data_base64": base64.b64encode(data).decode("ascii"),
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
    }
    encoded = avatar["data_base64"]
    assert isinstance(encoded, str)
    assert base64.b64decode(encoded, validate=True) == data
    assert initial.avatar.data == data


def test_empty_authoring_fields_and_initial_revision_are_preserved() -> None:
    initial = record()
    initial.character = CharacterDefinition(MindDefinition("A"), BodyDefinition("B"))
    initial.revision = 1
    initial.updated_at = initial.created_at
    document = run(initial)
    assert document["character"] == {
        "mind": {"name": "A", "personality": "", "knowledge": [], "current_mood": ""},
        "body": {"name": "B", "physical_description": "", "outfit": ""},
    }
    assert document["revision"] == 1
    assert document["updated_at"] == document["created_at"]
    assert document["avatar"] is None


def test_serialized_mutations_do_not_modify_record_or_other_invocations() -> None:
    initial = record()
    first = run(initial)
    second = run(initial)
    character = first["character"]
    assert isinstance(character, dict)
    mind = character["mind"]
    assert isinstance(mind, dict)
    knowledge = mind["knowledge"]
    assert isinstance(knowledge, list)
    knowledge.append("output-only")
    mind["name"] = "Changed"
    first["revision"] = 999
    assert initial.character.mind.knowledge == ["A private prior", "雪"]
    assert initial.character.mind.name == " Inês "
    assert initial.revision == 7
    assert second == run(initial)
    initial.character.mind.knowledge.append("input-only")
    assert knowledge == ["A private prior", "雪", "output-only"]


def test_missing_pipeline_stages_fail_explicitly() -> None:
    empty = Pipe()
    with pytest.raises(RuntimeError, match="requires record"):
        empty.encode_fields(timestamp_format="iso8601", avatar_encoding="base64")
    assert empty.container.document is None
    with pytest.raises(RuntimeError, match="requires encoded document"):
        empty.materialize()
    prepared = Pipe.get(record())
    with pytest.raises(RuntimeError, match="requires encoded document"):
        prepared.materialize()
    assert prepared.encode_fields(timestamp_format="iso8601", avatar_encoding="base64") is prepared
    assert prepared.materialize() is prepared.container.document
    assert prepared.materialize() is prepared.materialize()
