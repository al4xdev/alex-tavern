"""Safe extraction of a plugin ZIP: no absolute, traversal, link or special members.

Members are written one by one (never `extractall`) so the checks here are the only path
from archive names to files. Admission of the extracted root then applies the package rules.
"""

import hashlib
import stat
import zipfile
from pathlib import PurePosixPath
from typing import Self

from backend_logic.plugins.package.admit.run import run as admit
from backend_logic.plugins.package.contracts import PackageError, Sha256Digest
from backend_logic.plugins.store.contracts import StoreError

from .container import Container
from .contracts import Extracted, Input

# Bounds the bytes written while extracting, whatever the members declare.
_MAX_EXTRACTED_BYTES = 200 * 1024 * 1024
_ARCHIVE_ERRORS = (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, NotImplementedError)


def _member_path(name: str) -> PurePosixPath:
    if not name or "\\" in name or "\0" in name or name.startswith("/"):
        raise StoreError(f"Unsafe ZIP member: {name}")
    parts = name.rstrip("/").split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise StoreError(f"Unsafe ZIP member: {name}")
    return PurePosixPath(*parts)


def _member_kind(member: zipfile.ZipInfo) -> str:
    """Unix mode bits when the archive carries them; a trailing slash marks directories."""
    file_type = stat.S_IFMT(member.external_attr >> 16)
    if file_type == stat.S_IFLNK:
        raise StoreError(f"Symbolic links are not allowed: {member.filename}")
    if file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
        raise StoreError(f"Special files are not allowed: {member.filename}")
    return "directory" if member.is_dir() or file_type == stat.S_IFDIR else "file"


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        if not initial.archive.is_absolute() or not initial.scratch.is_absolute():
            raise ValueError("extraction requires absolute archive and scratch paths")
        if not initial.archive.is_file():
            raise StoreError(f"ZIP not found: {initial.archive}")
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _input(self) -> Input:
        if self.container.input is None:
            raise RuntimeError("extraction requires input")
        return self.container.input

    def digest(self) -> Self:
        hasher = hashlib.sha256()
        with self._input().archive.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                hasher.update(chunk)
        self.container.sha256 = Sha256Digest(hasher.hexdigest())
        return self

    def list_members(self) -> Self:
        """Every member is checked before anything is written; duplicates are refused."""
        try:
            with zipfile.ZipFile(self._input().archive) as archive:
                members = tuple(archive.infolist())
        except _ARCHIVE_ERRORS as error:
            raise StoreError(f"Invalid plugin ZIP: {error}") from None
        seen: set[PurePosixPath] = set()
        for member in members:
            path = _member_path(member.filename)
            _member_kind(member)
            if path in seen:
                raise StoreError(f"Duplicate ZIP member: {member.filename}")
            seen.add(path)
        self.container.members = members
        return self

    def extract(self) -> Self:
        members = self.container.members
        if members is None:
            raise RuntimeError("extraction requires checked members")
        destination = self._input().scratch / "package"
        destination.mkdir(mode=0o700)
        written = 0
        try:
            with zipfile.ZipFile(self._input().archive) as archive:
                for member in members:
                    target = destination.joinpath(*_member_path(member.filename).parts)
                    if _member_kind(member) == "directory":
                        target.mkdir(mode=0o700, parents=True, exist_ok=True)
                        continue
                    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    with archive.open(member) as source, target.open("xb") as sink:
                        while chunk := source.read(1024 * 1024):
                            written += len(chunk)
                            if written > _MAX_EXTRACTED_BYTES:
                                raise StoreError("Plugin ZIP expands beyond 200 MiB")
                            sink.write(chunk)
        except (*_ARCHIVE_ERRORS, RuntimeError) as error:
            # RuntimeError: encrypted members (zipfile asks for a password).
            raise StoreError(f"Invalid plugin ZIP: {error}") from None
        except FileExistsError:
            raise StoreError("ZIP members collide (a file and a directory share a name)") from None
        self.container.extracted = destination
        return self

    def locate_root(self) -> Self:
        """plugin.json at the archive root, or one top folder holding it (`__MACOSX` aside)."""
        extracted = self.container.extracted
        if extracted is None:
            raise RuntimeError("locating the root requires the extracted tree")
        if (extracted / "plugin.json").is_file():
            self.container.root = extracted
            return self
        children = [path for path in extracted.iterdir() if path.name != "__MACOSX"]
        if len(children) == 1 and children[0].is_dir() and (children[0] / "plugin.json").is_file():
            self.container.root = children[0]
            return self
        raise StoreError("ZIP must contain plugin.json at its root or in one top-level folder")

    def admit(self) -> Self:
        root = self.container.root
        extracted = self.container.extracted
        if root is None or extracted is None:
            raise RuntimeError("admission requires the package root")
        # Admission walks only `root`, so a `__MACOSX` sibling is never part of the package.
        try:
            self.container.package = admit(root)
        except PackageError as error:
            raise StoreError(f"Invalid plugin package: {error}") from None
        return self

    def materialize(self) -> Extracted:
        if self.container.package is None or self.container.sha256 is None:
            raise RuntimeError("extraction is incomplete")
        return Extracted(package=self.container.package, sha256=self.container.sha256)
