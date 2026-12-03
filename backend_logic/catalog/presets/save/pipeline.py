from copy import deepcopy
from datetime import timedelta
from typing import Literal, Self

from backend_logic.storage.files import AtomicWriteError, FileStore, PublicationStatus

from ..contracts import AvatarReference, PresetRecord, PresetView
from ..errors import PresetConflictError, PresetValidationError
from ..name import run as naming
from ..record.read import run as reading
from ..record.read.contracts import Input as RecordInput
from .avatar import run as admitting_avatar
from .container import Container
from .contracts import AvatarSelection, Clock, Input, Output
from .encode import run as encoding


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def validate_name(self, *, max_length: int) -> Self:
        if self.container.input is None:
            raise RuntimeError("preset save requires input")
        self.container.name = naming.run(self.container.input.name, max_length=max_length)
        return self

    def admit_character(self) -> Self:
        """Require input; validate nonblank mind/body names and declared character shape.

        Set a detached character without silently dropping fields, coercing private
        priors or changing the caller's authored names/text. No I/O or publication.
        """
        if self.container.input is None:
            raise RuntimeError("character admission requires input")
        character = self.container.input.character
        if not character.mind.name.strip() or not character.body.name.strip():
            raise PresetValidationError("invalid_character", "Character name cannot be empty.")
        # The typed boundary already declares the fields; do not round-trip through
        # a permissive parser that could coerce or discard authored private priors.
        self.container.character = deepcopy(character)
        return self

    def read_builtin(self, *, assets: FileStore) -> Self:
        if self.container.name is None:
            raise RuntimeError("save builtin lookup requires normalized name")
        self.container.builtin_read = reading.run(
            RecordInput(self.container.name, directory="characters"), store=assets
        )
        return self

    def reject_builtin(self) -> Self:
        """Require completed builtin read; present means builtin_character conflict.

        Only completed absence sets builtin_absent=True; corruption is not absence.
        """
        if self.container.builtin_read is None:
            raise RuntimeError("builtin protection requires completed lookup")
        if self.container.builtin_read.record is not None:
            raise PresetConflictError(
                "builtin_character",
                f"Built-in character '{self.container.builtin_read.record.preset_name}' "
                "is immutable. Save it with a new ID.",
            )
        self.container.builtin_absent = True
        return self

    def read_current(self, *, store: FileStore) -> Self:
        if self.container.name is None or self.container.builtin_absent is not True:
            raise RuntimeError("save current lookup requires immutable-source protection")
        self.container.current_read = reading.run(
            RecordInput(self.container.name, directory="presets"), store=store
        )
        return self

    def retain_avatar(self) -> Self:
        """Require current_read and input.avatar=None; set completed AvatarSelection.

        Retain a detached existing avatar, or None for creation/no existing avatar.
        An omitted avatar does not mean deleting the existing image.
        """
        if self.container.input is None or self.container.current_read is None:
            raise RuntimeError("avatar retention requires input and completed current lookup")
        if self.container.input.avatar is not None:
            raise RuntimeError("avatar retention requires an omitted avatar")
        current = self.container.current_read.record
        self.container.avatar = AvatarSelection(
            None if current is None else deepcopy(current.avatar)
        )
        return self

    def admit_avatar(self) -> Self:
        if self.container.input is None or self.container.input.avatar is None:
            raise RuntimeError("avatar admission requires submitted candidate")
        self.container.avatar = AvatarSelection(admitting_avatar.run(self.container.input.avatar))
        return self

    def read_time(self, *, clock: Clock) -> Self:
        """Require current lookup/avatar preparation; sample and validate aware UTC timestamp."""
        if self.container.current_read is None or self.container.avatar is None:
            raise RuntimeError("time sampling requires current lookup and avatar preparation")
        timestamp = clock.now()
        if timestamp.utcoffset() != timedelta(0):
            raise ValueError("Preset clock must return an aware UTC timestamp")
        self.container.timestamp = timestamp
        return self

    def admit_write(self, *, initial_revision: Literal[1]) -> Self:
        """Require input/current_read/timestamp; set revision/created_at only after admission.

        Existing record: require replace=True and matching positive expected_revision;
        otherwise replace_confirmation_required/revision_conflict. Increment once and
        preserve created_at. Absent record: require replace=False and expected_revision=None,
        else preset_missing; use initial_revision and timestamp. Do not write yet.
        """
        if self.container.input is None or self.container.current_read is None:
            raise RuntimeError("write admission requires input and completed current lookup")
        if self.container.timestamp is None:
            raise RuntimeError("write admission requires sampled time")
        initial = self.container.input
        current = self.container.current_read.record
        if current is None:
            if initial.replace or initial.expected_revision is not None:
                raise PresetConflictError(
                    "preset_missing", "The preset no longer exists. Save it as a new preset."
                )
            self.container.revision = initial_revision
            self.container.created_at = self.container.timestamp
        else:
            if not initial.replace:
                raise PresetConflictError(
                    "replace_confirmation_required",
                    f"Preset '{current.preset_name}' already exists. "
                    "Confirm replacement explicitly.",
                )
            if (
                initial.expected_revision is None
                or initial.expected_revision <= 0
                or initial.expected_revision != current.revision
            ):
                raise PresetConflictError(
                    "revision_conflict",
                    "This preset changed after it was opened. Reload it before replacing.",
                )
            self.container.revision = current.revision + 1
            self.container.created_at = current.created_at
        return self

    def prepare_record(self, *, schema_version: Literal[1]) -> Self:
        """Require admitted name/character/avatar/revision/created_at/timestamp; set record.

        Preserve the existing schema1 fields; updated_at uses the sampled instant.
        This is a candidate for publication, not evidence that a write occurred.
        """
        if (
            self.container.name is None
            or self.container.character is None
            or self.container.avatar is None
            or self.container.revision is None
            or self.container.created_at is None
            or self.container.timestamp is None
        ):
            raise RuntimeError(
                "record preparation requires admitted character, avatar and metadata"
            )
        self.container.record = PresetRecord(
            schema_version=schema_version,
            preset_name=self.container.name,
            character=self.container.character,
            avatar=self.container.avatar.value,
            revision=self.container.revision,
            created_at=self.container.created_at,
            updated_at=self.container.timestamp,
        )
        return self

    def encode_record(self) -> Self:
        if self.container.record is None:
            raise RuntimeError("preset encoding requires prepared record")
        self.container.document = encoding.run(self.container.record)
        return self

    def prepare_owner_view(self) -> Self:
        """Require prepared record; set owner PresetView with origin=user and avatar reference.

        Perform pure projection BEFORE publication so projection failure cannot
        obscure a completed write. No HTTP URL or character/model projection here.
        """
        if self.container.record is None:
            raise RuntimeError("owner projection requires prepared record")
        record = self.container.record
        avatar = record.avatar
        self.container.view = PresetView(
            schema_version=record.schema_version,
            preset_name=record.preset_name,
            character=deepcopy(record.character),
            avatar=None
            if avatar is None
            else AvatarReference(
                record.preset_name, record.revision, avatar.media_type, avatar.sha256, avatar.size
            ),
            revision=record.revision,
            created_at=record.created_at,
            updated_at=record.updated_at,
            origin="user",
        )
        return self

    def resolve_path(self, *, directory: str, suffix: str) -> Self:
        """Require admitted name; set confined user-store relative_path, never builtin path."""
        if self.container.name is None:
            raise RuntimeError("save path requires admitted name")
        if (directory, suffix) != ("presets", ".json"):
            raise ValueError("Preset publication requires the user presets JSON location")
        self.container.relative_path = f"{directory}/{self.container.name}{suffix}"
        return self

    def commit(self, *, store: FileStore) -> Self:
        """Require path/document/view and named lock; publish once and retain WriteReceipt.

        Propagate AtomicWriteError unchanged, including publication status. No retry
        or cancellable thread offload releasing the lock while a write continues.
        """
        if (
            self.container.relative_path is None
            or self.container.document is None
            or self.container.view is None
        ):
            raise RuntimeError("preset publication requires path, document and owner view")
        if self.container.receipt is not None:
            raise RuntimeError("preset publication was already attempted")
        try:
            self.container.receipt = store.write_json(
                self.container.relative_path, self.container.document
            )
        except AtomicWriteError as error:
            self.container.receipt = error.receipt
            raise
        return self

    def materialize(self) -> Output:
        """Require view and DURABLE receipt; partial publication cannot materialize success."""
        if self.container.view is None or self.container.receipt is None:
            raise RuntimeError("preset save result requires owner view and publication receipt")
        if self.container.receipt.status is not PublicationStatus.DURABLE:
            raise RuntimeError("preset save result requires durable publication")
        return Output(self.container.view, PublicationStatus.DURABLE)
