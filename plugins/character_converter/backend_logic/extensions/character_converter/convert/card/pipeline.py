import base64
import binascii
import json
from typing import Self

from backend_logic.commands.contracts import CommandError, CommandFile
from backend_logic.storage.files import JsonValue

from ...contracts import Card, CardChunk, CardVersion
from .container import Container
from .png import SIGNATURE, card_chunks


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: CommandFile) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _input(self) -> CommandFile:
        if self.container.input is None:
            raise RuntimeError("card reading requires the submitted file")
        return self.container.input

    def classify(self) -> Self:
        """PNG by name or signature, else JSON by name or media type; nothing else."""
        initial = self._input()
        name = initial.name.lower()
        if name.endswith(".png") or initial.data.startswith(SIGNATURE):
            self.container.kind = "png"
        elif name.endswith(".json") or initial.media_type == "application/json":
            self.container.kind = "json"
        else:
            raise CommandError(
                "unsupported_file",
                "Choose an open Character Card PNG or JSON file. "
                "JPEG, WebP, ZIP, and CHARX are not supported.",
            )
        return self

    def extract(self) -> Self:
        """The card JSON bytes: the whole JSON file, or the base64 `ccv3`/`chara` chunk."""
        initial, kind = self._input(), self.container.kind
        if kind is None:
            raise RuntimeError("extraction follows classification")
        if kind == "json":
            self.container.document_bytes = initial.data
            self.container.label = "Selected file"
            return self
        chunks = card_chunks(initial.data)
        chunk: CardChunk | None = (
            "ccv3" if "ccv3" in chunks else "chara" if "chara" in chunks else None
        )
        if chunk is None:
            raise CommandError(
                "card_metadata_missing",
                "This is an ordinary PNG. "
                "Choose an open Character Card PNG containing ccv3 or chara metadata.",
            )
        try:
            self.container.document_bytes = base64.b64decode(chunks[chunk], validate=True)
        except (ValueError, binascii.Error) as error:
            raise CommandError(
                "invalid_character_card", "Character Card metadata is not valid Base64."
            ) from error
        self.container.label = "Character Card metadata"
        self.container.chunk = chunk
        return self

    def decode(self) -> Self:
        raw, label = self.container.document_bytes, self.container.label
        if raw is None or label is None:
            raise RuntimeError("decoding follows extraction")
        try:
            value: JsonValue = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise CommandError(
                "invalid_character_card", f"{label} does not contain valid UTF-8 JSON."
            ) from error
        if not isinstance(value, dict):
            raise CommandError("invalid_character_card", f"{label} must contain a JSON object.")
        self.container.document = value
        self.container.decoded = True
        return self

    def admit(self) -> Self:
        """V3/V2 by `spec` with their `data` object; V1 is a top-level object with `name`."""
        if not self.container.decoded:
            raise RuntimeError("admission follows decoding")
        document = self.container.document
        spec = document.get("spec")
        version: CardVersion
        data: JsonValue
        if spec == "chara_card_v3":
            version, data = "v3", document.get("data")
        elif spec == "chara_card_v2":
            version, data = "v2", document.get("data")
        elif "name" in document:
            version, data = "v1", document
        else:
            raise CommandError(
                "unsupported_character_card",
                "JSON must use the open Character Card V1, V2, or V3 structure.",
            )
        if not isinstance(data, dict):
            raise CommandError("invalid_character_card", "Character Card data must be an object.")
        fields: dict[str, JsonValue] = {
            key: data[key]
            for key in (
                "name",
                "description",
                "personality",
                "scenario",
                "first_mes",
                "mes_example",
                "creator_notes",
                "tags",
                "alternate_greetings",
            )
            if key in data
        }
        name = fields.get("name")
        if not isinstance(name, str) or not name.strip():
            raise CommandError("invalid_character_card", "Character Card name cannot be empty.")
        self.container.card = Card(fields, version, self.container.chunk)
        return self

    def materialize(self) -> Card:
        if self.container.card is None:
            raise RuntimeError("card reading is incomplete")
        return self.container.card
