"""Preset contracts from store/presets.py; browser wire projection belongs to the HTTP app.

Record codecs retain schema version1 and its existing fields. Typed records are not
permission to fill missing persisted fields with authoring defaults. Character data
may include private priors: these owner-facing records are not model projections.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, NewType

from ..characters.contracts import CharacterDefinition

PresetName = NewType("PresetName", str)

type Origin = Literal["user", "builtin"]


@dataclass
class AvatarDefinition:
    media_type: Literal["image/webp"]
    data_base64: str


@dataclass
class StoredAvatar:
    """Admitted WebP bytes with digest/size; codec maps data to persisted data_base64.

    Admission must check actual container length, 256x256 dimensions, <=256KiB,
    and agreement of digest/size with bytes. The type does not prove those relations.
    """

    media_type: Literal["image/webp"]
    data: bytes
    sha256: str
    size: int


@dataclass
class AvatarReference:
    """Public metadata, not image bytes; the HTTP adapter builds the revisioned URL."""

    preset_name: PresetName
    revision: int
    media_type: Literal["image/webp"]
    sha256: str
    size: int


@dataclass
class PresetRecord:
    schema_version: Literal[1]
    preset_name: PresetName
    character: CharacterDefinition
    avatar: StoredAvatar | None
    revision: int
    created_at: datetime
    updated_at: datetime


@dataclass
class RecordRead:
    """Completed read, possibly absent. Container None instead means not read yet."""

    record: PresetRecord | None


@dataclass
class LocatedPreset:
    record: PresetRecord
    origin: Origin


@dataclass
class PresetView:
    schema_version: Literal[1]
    preset_name: PresetName
    character: CharacterDefinition
    avatar: AvatarReference | None
    revision: int
    created_at: datetime
    updated_at: datetime
    origin: Origin


@dataclass
class PresetSummary:
    preset_name: PresetName
    display_name: str
    revision: int
    updated_at: datetime
    avatar: AvatarReference | None
    origin: Origin
