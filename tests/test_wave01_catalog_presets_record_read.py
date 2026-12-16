"""Production preset record reads with synthetic documents and isolated storage."""

import base64
import hashlib
import json
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import pytest

from backend_logic.catalog.presets.contracts import PresetName
from backend_logic.catalog.presets.errors import PresetValidationError, ValidationCode
from backend_logic.catalog.presets.record.read.contracts import DocumentRead, Input
from backend_logic.catalog.presets.record.read.pipeline import Pipe
from backend_logic.catalog.presets.record.read.run import run
from backend_logic.storage.files import FileStore, JsonValue
from backend_logic.storage.paths import UnsafePathError


def _webp(chunk: bytes = b"VP8X", width: int = 256) -> bytes:
    if chunk == b"VP8X":
        payload = b"\0" * 4 + (width - 1).to_bytes(3, "little") + (255).to_bytes(3, "little")
    elif chunk == b"VP8 ":
        payload = b"\0" * 3 + b"\x9d\x01\x2a" + width.to_bytes(2, "little") + b"\0\x01"
    else:
        payload = b"\x2f" + ((width - 1) | (255 << 14)).to_bytes(4, "little")
    contents = b"WEBP" + chunk + len(payload).to_bytes(4, "little") + payload
    if len(payload) % 2:
        contents += b"\0"
    return b"RIFF" + len(contents).to_bytes(4, "little") + contents


def _avatar(data: bytes) -> dict[str, JsonValue]:
    return {
        "media_type": "image/webp",
        "data_base64": base64.b64encode(data).decode("ascii"),
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
    }


def _document() -> dict[str, JsonValue]:
    return {
        "schema_version": 1,
        "preset_name": "marina",
        "character": {
            "mind": {
                "name": "Marina",
                "personality": "curious",
                "knowledge": ["private prior", "knows the harbor"],
                "current_mood": "wary",
            },
            "body": {
                "name": "Marina",
                "physical_description": "short hair",
                "outfit": "blue coat",
            },
        },
        "avatar": None,
        "revision": 4,
        "created_at": "2026-10-12T12:30:00-03:00",
        "updated_at": "2026-10-13T15:30:00Z",
    }


def _decode(document: JsonValue) -> Pipe:
    pipe = Pipe.get(Input(PresetName("marina"), "presets"))
    pipe.container.document = DocumentRead(document)
    return pipe.decode_record(schema_version=1)


def test_real_run_reads_both_sources_and_preserves_fields(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    directories: tuple[Literal["presets", "characters"], ...] = ("presets", "characters")
    for directory in directories:
        document = _document()
        document["avatar"] = _avatar(_webp())
        store.write_json(f"{directory}/marina.json", document)
        before = store.read_bytes(f"{directory}/marina.json")
        record = run(Input(PresetName("marina"), directory), store=store).record
        assert record is not None
        assert record.schema_version == 1
        assert record.preset_name == "marina"
        assert record.revision == 4
        assert record.created_at == datetime(2026, 10, 12, 15, 30, tzinfo=UTC)
        assert record.updated_at == datetime(2026, 10, 13, 15, 30, tzinfo=UTC)
        assert record.created_at.tzinfo is UTC
        assert record.character.mind.name == "Marina"
        assert record.character.mind.personality == "curious"
        assert record.character.mind.current_mood == "wary"
        assert record.character.mind.knowledge == ["private prior", "knows the harbor"]
        assert record.character.body.name == "Marina"
        assert record.character.body.physical_description == "short hair"
        assert record.character.body.outfit == "blue coat"
        assert record.avatar is not None
        assert record.avatar.media_type == "image/webp"
        assert record.avatar.data == _webp()
        assert record.avatar.sha256 == hashlib.sha256(_webp()).hexdigest()
        assert record.avatar.size == len(_webp())
        assert store.read_bytes(f"{directory}/marina.json") == before


def test_missing_and_null_are_completed_absence_without_directory_creation(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    initial = Input(PresetName("marina"), "presets")
    assert run(initial, store=store).record is None
    assert not (tmp_path / "presets").exists()
    store.write_json("presets/marina.json", None)
    assert run(initial, store=store).record is None
    assert store.read_json("presets/marina.json") is None


def test_no_source_fallback_and_no_default_avatar(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    store.write_json("characters/marina.json", _document())
    assert run(Input(PresetName("marina"), "presets"), store=store).record is None
    record = run(Input(PresetName("marina"), "characters"), store=store).record
    assert record is not None
    assert record.avatar is None


def test_document_knowledge_is_not_aliased_and_materialize_does_not_reread() -> None:
    document = _document()
    before = deepcopy(document)
    pipe = _decode(document)
    result = pipe.materialize()
    assert result.record is not None
    result.record.character.mind.knowledge.append("later observation")
    assert document == before
    assert pipe.materialize() is result


def test_metadata_and_missing_persisted_fields_are_rejected() -> None:
    cases: list[JsonValue] = [[], False, "preset", 1]
    for key in _document():
        document = _document()
        del document[key]
        cases.append(document)
    replacements: list[tuple[str, JsonValue]] = [
        ("schema_version", 2),
        ("schema_version", True),
        ("schema_version", 1.0),
        ("preset_name", "someone-else"),
        ("preset_name", None),
        ("revision", 0),
        ("revision", -1),
        ("revision", True),
        ("revision", 1.0),
        ("created_at", "not a date"),
        ("created_at", "2026-10-12T12:00:00"),
        ("updated_at", None),
    ]
    for key, value in replacements:
        document = _document()
        document[key] = value
        cases.append(document)
    for candidate in cases:
        pipe = Pipe.get(Input(PresetName("marina"), "presets"))
        pipe.container.document = DocumentRead(candidate)
        with pytest.raises(PresetValidationError) as caught:
            pipe.decode_record(schema_version=1)
        assert caught.value.code == "invalid_preset"
        assert pipe.container.decoded is None
        with pytest.raises(RuntimeError):
            pipe.materialize()


def test_character_requires_persisted_fields_and_typed_nonempty_names() -> None:
    broken_characters: list[JsonValue] = [None, {}, {"mind": {}, "body": {}}]
    for section in ("mind", "body"):
        document = _document()
        character = document["character"]
        assert isinstance(character, dict)
        fields = character[section]
        assert isinstance(fields, dict)
        for key in fields:
            candidate = deepcopy(character)
            changed = candidate[section]
            assert isinstance(changed, dict)
            del changed[key]
            broken_characters.append(candidate)
        for value in ("", "  ", 1):
            candidate = deepcopy(character)
            changed = candidate[section]
            assert isinstance(changed, dict)
            changed["name"] = value
            broken_characters.append(candidate)
    invalid_knowledge: list[JsonValue] = ["not a list", ["valid", 1]]
    for knowledge in invalid_knowledge:
        document = _document()
        character = document["character"]
        assert isinstance(character, dict)
        mind = character["mind"]
        assert isinstance(mind, dict)
        mind["knowledge"] = knowledge
        broken_characters.append(character)
    for broken_character in broken_characters:
        document = _document()
        document["character"] = broken_character
        with pytest.raises(PresetValidationError) as caught:
            _decode(document)
        assert caught.value.code == "invalid_character"


def test_all_source_webp_header_variants_decode() -> None:
    for chunk in (b"VP8X", b"VP8 ", b"VP8L"):
        data = _webp(chunk)
        document = _document()
        document["avatar"] = _avatar(data)
        record = _decode(document).materialize().record
        assert record is not None and record.avatar is not None
        assert record.avatar.data == data


def test_invalid_avatar_bytes_and_metadata_are_not_repaired() -> None:
    cases: list[tuple[JsonValue, ValidationCode]] = [
        ([], "invalid_avatar"),
        ({}, "invalid_avatar"),
        (_avatar(b"not webp"), "invalid_avatar"),
        (_avatar(_webp(width=255)), "invalid_avatar"),
        (_avatar(_webp()[:-1]), "invalid_avatar"),
        (_avatar(b"x" * (256 * 1024 + 1)), "avatar_too_large"),
    ]
    replacements: list[tuple[str, JsonValue]] = [
        ("media_type", "image/png"),
        ("data_base64", "%%%"),
        ("data_base64", 123),
        ("sha256", "incorrect"),
        ("size", 1),
        ("size", True),
        ("size", float(len(_webp()))),
    ]
    for key, value in replacements:
        avatar = _avatar(_webp())
        avatar[key] = value
        cases.append((avatar, "invalid_avatar"))
    for key in _avatar(_webp()):
        avatar = _avatar(_webp())
        del avatar[key]
        cases.append((avatar, "invalid_avatar"))
    for candidate, code in cases:
        document = _document()
        document["avatar"] = candidate
        with pytest.raises(PresetValidationError) as caught:
            _decode(document)
        assert caught.value.code == code


def test_read_failures_propagate_without_absence_or_rewrite(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    initial = Input(PresetName("marina"), "presets")
    store.write_bytes("presets/marina.json", b"{bad json")
    with pytest.raises(json.JSONDecodeError):
        run(initial, store=store)
    assert store.read_bytes("presets/marina.json") == b"{bad json"

    class FailingStore(FileStore):
        def read_json(self, relative: str) -> JsonValue:
            assert relative == "presets/marina.json"
            raise PermissionError("synthetic inaccessible file")

    pipe = Pipe.get(initial).resolve_path(suffix=".json")
    with pytest.raises(PermissionError):
        pipe.read_document(store=FailingStore(tmp_path))
    assert pipe.container.document is None
    assert pipe.container.decoded is None


def test_path_confinement_rejects_forged_names_suffixes_and_symlinks(tmp_path: Path) -> None:
    for name in ("../marina", "/marina", "marina/x", " marina ", "", "a" * 65):
        pipe = Pipe.get(Input(PresetName(name), "presets"))
        with pytest.raises(PresetValidationError):
            pipe.resolve_path(suffix=".json")
        assert pipe.container.relative_path is None
    pipe = Pipe.get(Input(PresetName("marina"), "presets"))
    with pytest.raises(ValueError):
        pipe.resolve_path(suffix="/../../elsewhere")
    (tmp_path / "presets").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    with pytest.raises(UnsafePathError):
        run(Input(PresetName("marina"), "presets"), store=FileStore(tmp_path))


def test_incomplete_stages_fail_explicitly(tmp_path: Path) -> None:
    pipe = Pipe()
    with pytest.raises(RuntimeError):
        pipe.resolve_path(suffix=".json")
    with pytest.raises(RuntimeError):
        pipe.read_document(store=FileStore(tmp_path))
    with pytest.raises(RuntimeError):
        pipe.decode_record(schema_version=1)
    with pytest.raises(RuntimeError):
        pipe.materialize()
    pipe = Pipe.get(Input(PresetName("marina"), "presets"))
    with pytest.raises(RuntimeError):
        pipe.decode_record(schema_version=1)
