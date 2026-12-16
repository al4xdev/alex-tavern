from typing import Self

from backend_logic.storage.files import FileStore

from ..errors import PresetConflictError
from ..name import run as naming
from ..record.read import run as reading
from ..record.read.contracts import Input as RecordInput
from .container import Container
from .contracts import Input, Output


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
            raise RuntimeError("validate_name requires delete input")
        self.container.name = naming.run(self.container.input.name, max_length=max_length)
        return self

    def read_builtin(self, *, assets: FileStore) -> Self:
        """Check immutable source first, even when a user file with the same name exists."""
        if self.container.name is None:
            raise RuntimeError("read_builtin requires normalized name")
        self.container.builtin_read = reading.run(
            RecordInput(self.container.name, directory="characters"), store=assets
        )
        return self

    def reject_builtin(self) -> Self:
        """Require builtin_read; raise builtin_character conflict if present.

        Only completed absence sets builtin_absent=True; malformed builtin is
        not absence and must have failed in the reader before this stage.
        """
        if self.container.name is None or self.container.builtin_read is None:
            raise RuntimeError("reject_builtin requires normalized name and completed builtin read")
        if self.container.builtin_read.record is not None:
            raise PresetConflictError(
                "builtin_character",
                f"Built-in character '{self.container.name}' cannot be deleted.",
            )
        self.container.builtin_absent = True
        return self

    def read_current(self, *, store: FileStore) -> Self:
        if self.container.name is None or self.container.builtin_absent is not True:
            raise RuntimeError("read_current requires normalized name and immutable-source check")
        self.container.current_read = reading.run(
            RecordInput(self.container.name, directory="presets"), store=store
        )
        return self

    def mark_absent(self) -> Self:
        """Require current_read.record=None; set removed=False without mutation."""
        if self.container.current_read is None or self.container.current_read.record is not None:
            raise RuntimeError("mark_absent requires completed absent current read")
        self.container.removed = False
        return self

    def admit_revision(self) -> Self:
        """Require current record/input; check positive expected revision and equality.

        Mismatch raises revision_conflict, never a stale delete. Set
        revision_admitted=True only after agreement while the named lock is held.
        """
        if self.container.input is None or self.container.current_read is None:
            raise RuntimeError("admit_revision requires input and completed current read")
        record = self.container.current_read.record
        if record is None:
            raise RuntimeError("admit_revision requires current record")
        if self.container.input.expected_revision < 1:
            raise ValueError("expected_revision must be positive")
        if self.container.input.expected_revision != record.revision:
            raise PresetConflictError(
                "revision_conflict", "This preset changed. Reload it before deleting."
            )
        self.container.revision_admitted = True
        return self

    def remove_document(self, *, store: FileStore) -> Self:
        """Require name/current record/revision admission; confined unlink under caller lock.

        Set removed=True only after observed successful removal; other I/O failures
        propagate. No builtin mutation, retry, revision bump or directory creation.
        """
        if (
            self.container.name is None
            or self.container.current_read is None
            or self.container.current_read.record is None
            or self.container.builtin_absent is not True
            or self.container.revision_admitted is not True
        ):
            raise RuntimeError("remove_document requires current record and deletion admission")
        store.path(f"presets/{self.container.name}.json").unlink()
        self.container.removed = True
        return self

    def materialize(self) -> Output:
        """Require normalized name and completed removed flag, including legitimate False."""
        if self.container.name is None or self.container.removed is None:
            raise RuntimeError("materialize requires normalized name and completed removal")
        return Output(self.container.name, self.container.removed)
