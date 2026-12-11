import hashlib
import io
import zipfile
from typing import Self

from backend_logic.plugins.package.contracts import (
    AdmittedPackage,
    PackedPackage,
    Sha256Digest,
)
from backend_logic.storage.files import FileStore

from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: AdmittedPackage) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def write_archive(self) -> Self:
        """Sorted paths, fixed timestamp/mode/system and no compression.

        Stored members keep the digest independent of the local zlib build, so a bundled
        catalog source directory has the same key on every machine.
        """
        package = self.container.input
        if package is None:
            raise RuntimeError("packing requires an admitted package")
        store = FileStore(package.root)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
            for path in package.tree.files:
                info = zipfile.ZipInfo(str(path), date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                info.compress_type = zipfile.ZIP_STORED
                archive.writestr(info, store.read_bytes(str(path)))
        self.container.archive = buffer.getvalue()
        return self

    def digest(self) -> Self:
        if self.container.archive is None:
            raise RuntimeError("digest requires a written archive")
        self.container.sha256 = Sha256Digest(hashlib.sha256(self.container.archive).hexdigest())
        return self

    def materialize(self) -> PackedPackage:
        if self.container.archive is None or self.container.sha256 is None:
            raise RuntimeError("packing is incomplete")
        return PackedPackage(archive=self.container.archive, sha256=self.container.sha256)
