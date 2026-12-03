"""Private, single-file atomic publication with an explicit durability receipt.

These synchronous mechanisms never acquire transaction locks. The caller holds
its runtime's session/named lock across the entire read/modify/write operation.
Do not offload a write to a thread and release that lock on coroutine cancellation:
thread cancellation does not stop filesystem effects. There is no multi-file
transaction, compare-and-swap, automatic retry or rollback after publication.

The existing root is supplied by trusted composition. Existing directory modes
are not changed; composition owns their privacy. Newly created directories use
0700, newly published files use 0600 (also when replacing a permissive old file).
Durability requires a POSIX filesystem supporting directory fsync and atomic
same-directory replace. Concurrent hostile filesystem writers are out of scope.
"""

import json
import math
import os
import stat
import tempfile
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import cast

from .paths import absolute_root, confined_path

type JsonValue = None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]


class PublicationStatus(StrEnum):
    NOT_PUBLISHED = "not_published"
    PUBLISHED_NOT_DURABLE = "published_not_durable"
    DURABLE = "durable"


@dataclass(frozen=True)
class WriteReceipt:
    path: Path
    status: PublicationStatus
    size_bytes: int | None

    @property
    def published(self) -> bool:
        return self.status is not PublicationStatus.NOT_PUBLISHED

    @property
    def durable(self) -> bool:
        return self.status is PublicationStatus.DURABLE


class AtomicWriteError(OSError):
    """Publication failed; inspect receipt before deciding recovery.

    NOT_PUBLISHED means the target was not replaced, not that no effects occurred:
    private parent directories may have been created. PUBLISHED_NOT_DURABLE means
    the new bytes are visible but crash durability is unconfirmed. Never treat
    that status as rollback. DURABLE can accompany a later descriptor-close error.
    cleanup_failed reports failed file/descriptor cleanup; temporary_path is set
    only when removing our own temporary file failed.
    The underlying exception is retained as __cause__, never included in str.
    """

    def __init__(
        self,
        receipt: WriteReceipt,
        phase: str,
        *,
        cleanup_failed: bool = False,
        temporary_path: Path | None = None,
    ) -> None:
        self.receipt = receipt
        self.phase = phase
        self.cleanup_failed = cleanup_failed
        self.temporary_path = temporary_path
        super().__init__(f"Atomic write failed during {phase}: {receipt.status.value}")


def _validate_json(value: object) -> None:
    """No implicit tuple encoding, numeric object keys, or nonfinite numbers."""
    if value is None or type(value) in (bool, int, str):
        return
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError("JSON numbers must be finite")
        return
    if type(value) is list:
        for item in value:
            _validate_json(item)
        return
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise TypeError("JSON object keys must be strings")
            _validate_json(item)
        return
    raise TypeError("Value is not a JSON value")


def _unique_object(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON object contains duplicate keys")
        result[key] = value
    return result


class FileStore:
    """An existing absolute root and relative-only file operations.

    Construct one store per desired boundary, using explicit RuntimePaths values.
    Construction checks the filesystem but never creates a directory or reads
    contents. The path() result is a validated snapshot, not a capability: other
    mechanisms accepting it must revalidate if the filesystem can have changed.
    """

    def __init__(self, root: Path) -> None:
        self._root = absolute_root(root)
        if not self._root.is_dir():
            raise NotADirectoryError("FileStore requires an existing directory root")

    @property
    def root(self) -> Path:
        return self._root

    def path(self, relative: str) -> Path:
        return confined_path(self._root, relative)

    def read_bytes(self, relative: str) -> bytes:
        """Missing, corrupt, symlink and I/O errors propagate without defaults."""
        path = self.path(relative)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("Storage reads require a regular file")
            stream = os.fdopen(fd, "rb")
        except BaseException:
            os.close(fd)
            raise
        with stream:
            return stream.read()

    def read_json(self, relative: str) -> JsonValue:
        """Parse strict JSON; JSON null is None, absence is FileNotFoundError."""
        value: object = json.loads(
            self.read_bytes(relative).decode("utf-8"), object_pairs_hook=_unique_object
        )
        _validate_json(value)
        return cast(JsonValue, value)

    def write_json(self, relative: str, value: JsonValue) -> WriteReceipt:
        path = self.path(relative)
        try:
            _validate_json(value)
            text = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
            payload = text.encode("utf-8")
        except Exception as error:
            receipt = WriteReceipt(path, PublicationStatus.NOT_PUBLISHED, None)
            raise AtomicWriteError(receipt, "serialize") from error
        return self.write_bytes(relative, payload)

    def _prepare_parent(self, parent: Path) -> None:
        # Never create ancestors outside the configured root. Sync each new
        # directory entry before publication so success includes its ancestry.
        current = self._root
        for part in parent.relative_to(self._root).parts:
            child = current / part
            try:
                child.mkdir(mode=0o700)
            except FileExistsError:
                if not child.is_dir():
                    raise NotADirectoryError("Storage parent is not a directory") from None
            else:
                fd = os.open(current, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            current = child

    def write_bytes(self, relative: str, payload: bytes) -> WriteReceipt:
        """Publish immediately. Argument/path errors precede any write effects.

        Other ordinary errors raise AtomicWriteError with exact publication
        status. Base exceptions retain their type; best-effort temp cleanup also
        runs for those, but synchronous process interruption is not a rollback.
        """
        path = self.path(relative)
        if not isinstance(payload, bytes):
            raise TypeError("Storage payload must be bytes")
        status = PublicationStatus.NOT_PUBLISHED
        phase = "prepare"
        temporary: Path | None = None
        directory_fd: int | None = None
        cleanup_failed = False
        leftover: Path | None = None
        try:
            self._prepare_parent(path.parent)
            directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            phase = "temporary"
            fd, name = tempfile.mkstemp(prefix=".atomic-", suffix=".tmp", dir=path.parent)
            temporary = Path(name)
            try:
                stream = os.fdopen(fd, "wb")
            except BaseException:
                os.close(fd)
                raise
            with stream:
                os.fchmod(stream.fileno(), 0o600)
                phase = "write"
                stream.write(payload)
                phase = "flush"
                stream.flush()
                phase = "file_fsync"
                os.fsync(stream.fileno())
                phase = "file_close"
            phase = "replace"
            self.path(relative)
            os.replace(temporary, path)
            status = PublicationStatus.PUBLISHED_NOT_DURABLE
            temporary = None
            phase = "directory_fsync"
            os.fsync(directory_fd)
            status = PublicationStatus.DURABLE
            phase = "close"
            fd_to_close, directory_fd = directory_fd, None
            os.close(fd_to_close)
        except BaseException as error:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    cleanup_failed = True
                    leftover = temporary
            if directory_fd is not None:
                try:
                    os.close(directory_fd)
                except OSError:
                    cleanup_failed = True
            if not isinstance(error, Exception):
                raise
            receipt = WriteReceipt(path, status, len(payload))
            raise AtomicWriteError(
                receipt,
                phase,
                cleanup_failed=cleanup_failed,
                temporary_path=leftover,
            ) from error
        return WriteReceipt(path, status, len(payload))
