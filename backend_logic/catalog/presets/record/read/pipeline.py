import base64
import binascii
import hashlib
import re
from datetime import UTC, datetime
from typing import Literal, Self

from backend_logic.catalog.characters.contracts import (
    BodyDefinition,
    CharacterDefinition,
    MindDefinition,
)
from backend_logic.storage.files import FileStore, JsonValue

from ...contracts import PresetRecord, RecordRead, StoredAvatar
from ...errors import PresetValidationError
from .container import Container
from .contracts import DocumentRead, Input


def _object(value: JsonValue) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise PresetValidationError("invalid_preset", "Preset fields must be objects.")
    return value


def _required(value: dict[str, JsonValue], key: str) -> JsonValue:
    if key not in value:
        raise PresetValidationError("invalid_preset", "Preset fields are incomplete.")
    return value[key]


def _text(value: dict[str, JsonValue], key: str) -> str:
    text = _required(value, key)
    if not isinstance(text, str):
        raise PresetValidationError("invalid_preset", "Preset text fields must be strings.")
    return text


def _timestamp(value: dict[str, JsonValue], key: str) -> datetime:
    try:
        timestamp = datetime.fromisoformat(_text(value, key))
    except ValueError as error:
        raise PresetValidationError("invalid_preset", "Preset timestamp is invalid.") from error
    if timestamp.utcoffset() is None:
        raise PresetValidationError("invalid_preset", "Preset timestamp requires a timezone.")
    return timestamp.astimezone(UTC)


def _character(value: JsonValue) -> CharacterDefinition:
    try:
        character = _object(value)
        if set(character) != {"mind", "body"}:
            raise PresetValidationError(
                "invalid_character", "Character must contain mind and body."
            )
        mind = _object(character["mind"])
        body = _object(character["body"])
        knowledge_value = _required(mind, "knowledge")
        if not isinstance(knowledge_value, list):
            raise PresetValidationError("invalid_character", "Character knowledge must be a list.")
        knowledge: list[str] = []
        for item in knowledge_value:
            if not isinstance(item, str):
                raise PresetValidationError(
                    "invalid_character", "Character knowledge must be text."
                )
            knowledge.append(item)
        result = CharacterDefinition(
            MindDefinition(
                name=_text(mind, "name"),
                personality=_text(mind, "personality"),
                knowledge=knowledge,
                current_mood=_text(mind, "current_mood"),
            ),
            BodyDefinition(
                name=_text(body, "name"),
                physical_description=_text(body, "physical_description"),
                outfit=_text(body, "outfit"),
            ),
        )
    except PresetValidationError as error:
        raise PresetValidationError(
            "invalid_character", "Character fields are incomplete or invalid."
        ) from error
    if not result.mind.name.strip() or not result.body.name.strip():
        raise PresetValidationError("invalid_character", "Character name cannot be empty.")
    return result


def _webp_dimensions(data: bytes) -> tuple[int, int] | None:
    position = 12
    while position + 8 <= len(data):
        chunk_type = data[position : position + 4]
        size = int.from_bytes(data[position + 4 : position + 8], "little")
        payload = data[position + 8 : position + 8 + size]
        if len(payload) != size:
            return None
        if chunk_type == b"VP8X" and size >= 10:
            return (
                1 + int.from_bytes(payload[4:7], "little"),
                1 + int.from_bytes(payload[7:10], "little"),
            )
        if chunk_type == b"VP8 " and size >= 10 and payload[3:6] == b"\x9d\x01\x2a":
            return (
                int.from_bytes(payload[6:8], "little") & 0x3FFF,
                int.from_bytes(payload[8:10], "little") & 0x3FFF,
            )
        if chunk_type == b"VP8L" and size >= 5 and payload[0] == 0x2F:
            bits = int.from_bytes(payload[1:5], "little")
            return (1 + (bits & 0x3FFF), 1 + ((bits >> 14) & 0x3FFF))
        position += 8 + size + (size % 2)
    return None


def _avatar(value: JsonValue) -> StoredAvatar | None:
    if value is None:
        return None
    try:
        avatar = _object(value)
        if _text(avatar, "media_type") != "image/webp":
            raise ValueError("unsupported media type")
        data = base64.b64decode(_text(avatar, "data_base64"), validate=True)
        digest = _text(avatar, "sha256")
        size = _required(avatar, "size")
    except (ValueError, binascii.Error) as error:
        raise PresetValidationError("invalid_avatar", "Avatar fields are invalid.") from error
    if len(data) > 256 * 1024:
        raise PresetValidationError("avatar_too_large", "Processed avatar exceeds 256 KiB.")
    if (
        len(data) < 12
        or data[:4] != b"RIFF"
        or data[8:12] != b"WEBP"
        or int.from_bytes(data[4:8], "little") + 8 != len(data)
        or _webp_dimensions(data) != (256, 256)
    ):
        raise PresetValidationError("invalid_avatar", "Avatar must be a 256 by 256 WebP image.")
    if type(size) is not int or size != len(data) or digest != hashlib.sha256(data).hexdigest():
        raise PresetValidationError(
            "invalid_avatar", "Avatar digest or size does not match its data."
        )
    return StoredAvatar("image/webp", data, digest, size)


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def resolve_path(self, *, suffix: str) -> Self:
        """Require input; set a confined relative path for the normalized identity."""
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Preset path requires input.")
        # Names arrive admitted; reject a forged identity rather than normalize it
        # and silently redirect a discovery result to a different file.
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?", initial.name):
            raise PresetValidationError("invalid_preset_name", "Preset identity is not canonical.")
        if initial.directory not in ("presets", "characters") or suffix != ".json":
            raise ValueError("Preset records require their declared directory and JSON suffix.")
        self.container.relative_path = f"{initial.directory}/{initial.name}{suffix}"
        return self

    def read_document(self, *, store: FileStore) -> Self:
        """Require relative_path; set DocumentRead, handling only missing-file absence.

        Propagate malformed JSON and other I/O failures. Never create asset/user dirs.
        The caller owns the preset lock; do not reacquire a non-reentrant lock here.
        """
        relative_path = self.container.relative_path
        if relative_path is None:
            raise RuntimeError("Preset read requires a resolved path.")
        try:
            value = store.read_json(relative_path)
        except FileNotFoundError:
            value = None
        self.container.document = DocumentRead(value)
        return self

    def decode_record(self, *, schema_version: Literal[1]) -> Self:
        """Require completed document; set RecordRead(None) for null/absence, else a record.

        Require existing schema1 fields, typed character/metadata/avatar, identity
        consistency and positive revision; parse timestamps to aware UTC datetime.
        Decode avatar Base64 to bytes without dropping its digest/size metadata.
        Never use authoring defaults to mask absent persisted fields or return an
        unvalidated generic dict. Detailed codec transformations remain to be split
        if their implementation needs a child, not delegated as an unspecified blob.
        """
        initial = self.container.input
        document = self.container.document
        if initial is None or document is None:
            raise RuntimeError("Preset decoding requires input and a completed document read.")
        if document.value is None:
            self.container.decoded = RecordRead(None)
            return self
        value = _object(document.value)
        version = _required(value, "schema_version")
        if type(version) is not int or version != schema_version:
            raise PresetValidationError("invalid_preset", "Preset does not use schema version 1.")
        if _text(value, "preset_name") != initial.name:
            raise PresetValidationError(
                "invalid_preset", "Preset identity does not match its path."
            )
        revision = _required(value, "revision")
        if type(revision) is not int or revision < 1:
            raise PresetValidationError(
                "invalid_preset", "Preset revision must be a positive integer."
            )
        record = PresetRecord(
            schema_version=schema_version,
            preset_name=initial.name,
            character=_character(_required(value, "character")),
            avatar=_avatar(_required(value, "avatar")),
            revision=revision,
            created_at=_timestamp(value, "created_at"),
            updated_at=_timestamp(value, "updated_at"),
        )
        self.container.decoded = RecordRead(record)
        return self

    def materialize(self) -> RecordRead:
        """Require decoded, including legitimate absence; no origin or HTTP projection here."""
        decoded = self.container.decoded
        if decoded is None:
            raise RuntimeError("Preset result requires completed decoding.")
        return decoded
