import hashlib
import json
import os
import re
from pathlib import Path
from typing import Self

from backend_logic.plugins.contracts import PluginId, parse_plugin_id
from backend_logic.plugins.package.contracts import Sha256Digest
from backend_logic.plugins.package.version import SemVer, VersionError
from backend_logic.storage.files import FileStore, JsonValue

from .container import Container
from .contracts import (
    STARTED_DIRECTORY,
    ActivationFingerprint,
    ActivePointer,
    InvalidPointer,
    Output,
)

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _decode(plugin_id: PluginId, document: JsonValue) -> ActivePointer:
    """Raises ValueError naming the first deviation from the exact pointer document."""
    if not isinstance(document, dict):
        raise ValueError("pointer must be a JSON object")
    keys = {"plugin_id", "version", "sha256", "order"}
    if set(document) != keys:
        raise ValueError(f"pointer keys must be exactly {sorted(keys)}")
    if document["plugin_id"] != plugin_id:
        raise ValueError("pointer plugin_id does not match its file name")
    raw_version = document["version"]
    raw_sha = document["sha256"]
    order = document["order"]
    if not isinstance(raw_version, str):
        raise ValueError("pointer version must be a string")
    try:
        version = SemVer.parse(raw_version)
    except VersionError as error:
        raise ValueError(f"pointer version: {error}") from None
    if not isinstance(raw_sha, str) or not _SHA256.fullmatch(raw_sha):
        raise ValueError("pointer sha256 must be 64 lowercase hexadecimal characters")
    if type(order) is not int or order < 0:
        raise ValueError("pointer order must be a non-negative integer")
    return ActivePointer(plugin_id, version, Sha256Digest(raw_sha), order)


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Path) -> Self:
        if not initial.is_absolute():
            raise ValueError("the data root must be absolute")
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def _root(self) -> Path:
        if self.container.input is None:
            raise RuntimeError("pointer reading requires a data root")
        return self.container.input

    def list_files(self) -> Self:
        """`*.json` entries only: atomic-write temporaries (`.atomic-*.tmp`) are not pointers."""
        directory = FileStore(self._root()).path(STARTED_DIRECTORY)
        candidates: list[PluginId] = []
        ignored: list[str] = []
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(
                    (entry.name, entry.is_file(follow_symlinks=False)) for entry in iterator
                )
        except FileNotFoundError:
            entries = []
        for name, regular in entries:
            if not name.endswith(".json"):
                continue
            plugin_id = parse_plugin_id(name.removesuffix(".json"))
            if plugin_id is None or not regular:
                ignored.append(name)
            else:
                candidates.append(plugin_id)
        self.container.candidates = tuple(candidates)
        self.container.ignored_files = tuple(ignored)
        return self

    def decode_pointers(self) -> Self:
        candidates = self.container.candidates
        if candidates is None:
            raise RuntimeError("decoding requires listed pointer files")
        store = FileStore(self._root())
        pointers: list[ActivePointer] = []
        invalid: list[InvalidPointer] = []
        for plugin_id in candidates:
            try:
                document = store.read_json(f"{STARTED_DIRECTORY}/{plugin_id}.json")
                pointers.append(_decode(plugin_id, document))
            except (OSError, ValueError) as error:
                invalid.append(InvalidPointer(plugin_id, f"activation pointer: {error}"))
        pointers.sort(key=lambda pointer: (pointer.order, pointer.plugin_id))
        self.container.pointers = tuple(pointers)
        self.container.invalid = tuple(invalid)
        return self

    def fingerprint(self) -> Self:
        """Any activation change (a pointer added, removed, re-pinned, re-ordered or broken)
        changes the fingerprint, which gives previously blamed plugins a fresh chance."""
        pointers = self.container.pointers
        invalid = self.container.invalid
        if pointers is None or invalid is None:
            raise RuntimeError("fingerprinting requires decoded pointers")
        rows = sorted(
            (str(pointer.plugin_id), str(pointer.version), str(pointer.sha256), pointer.order)
            for pointer in pointers
        )
        canonical: list[JsonValue] = [[*row] for row in rows]
        broken: list[JsonValue] = []
        broken.extend(sorted(item.plugin_id for item in invalid))
        canonical.append(broken)
        text = json.dumps(canonical, separators=(",", ":"))
        self.container.fingerprint = ActivationFingerprint(
            hashlib.sha256(text.encode("utf-8")).hexdigest()
        )
        return self

    def materialize(self) -> Output:
        c = self.container
        if c.pointers is None or c.invalid is None or c.ignored_files is None:
            raise RuntimeError("pointer reading is incomplete")
        if c.fingerprint is None:
            raise RuntimeError("pointer reading is incomplete")
        return Output(
            pointers=c.pointers,
            invalid=c.invalid,
            ignored_files=c.ignored_files,
            fingerprint=c.fingerprint,
        )
