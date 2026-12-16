from copy import deepcopy
from typing import Self

from backend_logic.storage.files import FileStore

from ..contracts import AvatarReference, LocatedPreset, PresetView
from ..name import run as naming
from ..record.read import run as reading
from ..record.read.contracts import Input as RecordInput
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def validate_name(self, *, max_length: int) -> Self:
        """Require input; trim/validate source preset-name grammar and set nominal name.

        The normalized identity MUST own the subsequent lock, not the untrimmed input.
        No filesystem access, preset selection or replacement of the caller's input.
        """
        if self.container.input is None:
            raise RuntimeError("validate_name requires preset input")
        self.container.name = naming.run(self.container.input.name, max_length=max_length)
        return self

    def read_user(self, *, store: FileStore) -> Self:
        """Under the named lock, set completed user_read; malformed records must propagate."""
        if self.container.name is None:
            raise RuntimeError("read_user requires normalized preset name")
        self.container.user_read = reading.run(
            RecordInput(self.container.name, directory="presets"), store=store
        )
        return self

    def read_builtin(self, *, assets: FileStore) -> Self:
        """Only after a completed absent user read, set builtin_read through the child."""
        if self.container.name is None or self.container.user_read is None:
            raise RuntimeError("read_builtin requires normalized name and completed user read")
        if self.container.user_read.record is not None:
            raise RuntimeError("a present user preset must not be replaced by a builtin")
        self.container.builtin_read = reading.run(
            RecordInput(self.container.name, directory="characters"), store=assets
        )
        return self

    def select_source(self) -> Self:
        """Require completed user read and builtin read iff absent; set selected with origin.

        Both absent raises FileNotFoundError. Invalid/unreadable records are errors,
        not absence. Do not suppress a corrupt user record to reveal a builtin.
        """
        user_read = self.container.user_read
        if user_read is None:
            raise RuntimeError("select_source requires completed user read")
        if user_read.record is not None:
            self.container.selected = LocatedPreset(user_read.record, origin="user")
        else:
            builtin_read = self.container.builtin_read
            if builtin_read is None:
                raise RuntimeError(
                    "select_source requires completed builtin read after user absence"
                )
            if builtin_read.record is None:
                raise FileNotFoundError("Preset not found")
            self.container.selected = LocatedPreset(builtin_read.record, origin="builtin")
        return self

    def project_owner_view(self) -> Self:
        """Require selected; set view retaining authoring data but replacing avatar bytes by refs.

        This is owner-facing catalog data, NOT a character/narrator/renderer projection.
        HTTP URL, ETag and response status formatting belong to backend_frontend.
        """
        selected = self.container.selected
        if selected is None:
            raise RuntimeError("project_owner_view requires selected preset")
        record = selected.record
        avatar = record.avatar
        reference = (
            None
            if avatar is None
            else AvatarReference(
                preset_name=record.preset_name,
                revision=record.revision,
                media_type=avatar.media_type,
                sha256=avatar.sha256,
                size=avatar.size,
            )
        )
        self.container.view = PresetView(
            schema_version=record.schema_version,
            preset_name=record.preset_name,
            character=deepcopy(record.character),
            avatar=reference,
            revision=record.revision,
            created_at=record.created_at,
            updated_at=record.updated_at,
            origin=selected.origin,
        )
        return self

    def materialize(self) -> PresetView:
        """Require view; no extra I/O and no permissive serialization of the whole container."""
        if self.container.view is None:
            raise RuntimeError("materialize requires owner view")
        return self.container.view
