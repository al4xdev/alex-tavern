from typing import Self

from backend_logic.storage.files import FileStore

from ...contracts import AvatarReference, PresetSummary
from ...errors import PresetValidationError
from ...name import run as naming
from ...record.read import run as reading
from ...record.read.contracts import Input as RecordInput
from ..contracts import Candidate
from .container import Container
from .contracts import Output


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Candidate) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def validate_name(self, *, max_length: int) -> Self:
        if self.container.input is None:
            raise RuntimeError("list entry requires source candidate")
        self.container.name = naming.run(self.container.input.name, max_length=max_length)
        return self

    def confirm_source_identity(self) -> Self:
        """Require input/name; reject a discovered filename changed by normalization.

        Source list_presets reads the EXACT discovered stem (`_read(path.stem)`), never
        another path. Equality of stem and admitted name keeps that identity; a stem the
        name rule would trim/redirect raises invalid_preset_name before any record read
        or lock. Residual divergence: source would still list a non-canonical stem,
        while the shared record read here only accepts canonical names (fails closed).
        """
        if self.container.input is None or self.container.name is None:
            raise RuntimeError("source identity requires candidate and admitted name")
        if self.container.input.name != self.container.name:
            raise PresetValidationError(
                "invalid_preset_name", "Discovered preset filename is not a canonical name."
            )
        self.container.source_identity_confirmed = True
        return self

    def read_record(self, *, store: FileStore, assets: FileStore) -> Self:
        if self.container.input is None or self.container.name is None:
            raise RuntimeError("list entry read requires origin and admitted identity")
        if self.container.source_identity_confirmed is not True:
            raise RuntimeError("list entry must preserve its discovered file identity")
        if self.container.input.origin == "builtin":
            self.container.record = reading.run(
                RecordInput(self.container.name, directory="characters"), store=assets
            )
        else:
            self.container.record = reading.run(
                RecordInput(self.container.name, directory="presets"), store=store
            )
        return self

    def project_summary(self) -> Self:
        """Require completed record and source; set Output(None) for absence only.

        For a record, retain its name, mind display name, revision, updated_at,
        origin and avatar reference. Never include private priors or image bytes;
        never consult the other source or substitute a fallback record.
        """
        if self.container.input is None or self.container.record is None:
            raise RuntimeError("list entry summary requires source and completed record read")
        record = self.container.record.record
        if record is None:
            self.container.output = Output(None)
        else:
            avatar = record.avatar
            self.container.output = Output(
                PresetSummary(
                    preset_name=record.preset_name,
                    display_name=record.character.mind.name,
                    revision=record.revision,
                    updated_at=record.updated_at,
                    avatar=(
                        AvatarReference(
                            preset_name=record.preset_name,
                            revision=record.revision,
                            media_type=avatar.media_type,
                            sha256=avatar.sha256,
                            size=avatar.size,
                        )
                        if avatar is not None
                        else None
                    ),
                    origin=self.container.input.origin,
                )
            )
        return self

    def materialize(self) -> Output:
        """Require completed output; no extra read, fallback or lock acquisition."""
        if self.container.output is None:
            raise RuntimeError("list entry requires completed summary projection")
        return self.container.output
