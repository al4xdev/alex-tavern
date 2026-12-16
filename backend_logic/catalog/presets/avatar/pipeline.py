from typing import Self

from backend_logic.storage.files import FileStore

from ..contracts import StoredAvatar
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
        if self.container.input is None:
            raise RuntimeError("avatar read requires input")
        self.container.name = naming.run(self.container.input.name, max_length=max_length)
        return self

    def read_user(self, *, store: FileStore) -> Self:
        if self.container.name is None:
            raise RuntimeError("avatar read requires normalized name")
        self.container.user_read = reading.run(
            RecordInput(self.container.name, directory="presets"), store=store
        )
        return self

    def read_builtin(self, *, assets: FileStore) -> Self:
        if self.container.name is None or self.container.user_read is None:
            raise RuntimeError("builtin avatar lookup requires completed user read")
        if self.container.user_read.record is not None:
            raise RuntimeError("a present user record forbids builtin avatar fallback")
        self.container.builtin_read = reading.run(
            RecordInput(self.container.name, directory="characters"), store=assets
        )
        return self

    def select_avatar(self) -> Self:
        """Require user read, and builtin read iff absent; set the selected record's avatar.

        Missing record/avatar raises FileNotFoundError. A present user record with
        no avatar does NOT inherit an identically named builtin's image.
        No character fields or private priors belong to this output.
        """
        if self.container.user_read is None:
            raise RuntimeError("avatar selection requires completed user read")
        record = self.container.user_read.record
        if record is None:
            if self.container.builtin_read is None:
                raise RuntimeError("absent user requires completed builtin read")
            record = self.container.builtin_read.record
        if record is None or record.avatar is None:
            raise FileNotFoundError("Preset avatar not found")
        avatar = record.avatar
        # Bytes are immutable; copy the mutable metadata record so callers cannot
        # alter the admitted preset through the image-only output.
        self.container.avatar = StoredAvatar(
            media_type=avatar.media_type,
            data=avatar.data,
            sha256=avatar.sha256,
            size=avatar.size,
        )
        return self

    def materialize(self) -> StoredAvatar:
        """Require avatar; return bytes/digest/media metadata, not HTTP response or whole preset."""
        if self.container.avatar is None:
            raise RuntimeError("avatar output requires selected image")
        return self.container.avatar
