import base64
from typing import Literal, Self

from backend_logic.storage.files import JsonValue

from ...contracts import PresetRecord
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: PresetRecord) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def encode_fields(
        self, *, timestamp_format: Literal["iso8601"], avatar_encoding: Literal["base64"]
    ) -> Self:
        """Require record; set an external JSON object with all schema1 fields.

        Emit schema_version, preset_name, complete mind/body character, nullable avatar,
        revision, created_at, updated_at. UTC timestamps use ISO8601; avatar data maps
        to data_base64 and retains media_type/digest/size. Never serialize origin,
        owner URLs, caller flags, publication receipt or a pipeline Container.
        """
        if self.container.input is None:
            raise RuntimeError("preset encoding requires record")
        record = self.container.input
        mind = record.character.mind
        body = record.character.body
        avatar = record.avatar
        self.container.document = {
            "schema_version": record.schema_version,
            "preset_name": record.preset_name,
            "character": {
                "mind": {
                    "name": mind.name,
                    "personality": mind.personality,
                    "knowledge": list(mind.knowledge),
                    "current_mood": mind.current_mood,
                },
                "body": {
                    "name": body.name,
                    "physical_description": body.physical_description,
                    "outfit": body.outfit,
                },
            },
            "avatar": (
                None
                if avatar is None
                else {
                    "media_type": avatar.media_type,
                    "data_base64": base64.b64encode(avatar.data).decode("ascii"),
                    "sha256": avatar.sha256,
                    "size": avatar.size,
                }
            ),
            "revision": record.revision,
            "created_at": record.created_at.isoformat(),
            "updated_at": record.updated_at.isoformat(),
        }
        return self

    def materialize(self) -> dict[str, JsonValue]:
        """Require encoded document. Generic JSON exists only at this serialization boundary."""
        if self.container.document is None:
            raise RuntimeError("preset encoding requires encoded document")
        return self.container.document
