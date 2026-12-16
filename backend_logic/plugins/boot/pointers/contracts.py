"""Activation pointers, one per active plugin id: `plugins/started/<id>.json`.

Exact document: `{"plugin_id": str, "version": str, "sha256": str, "order": int}`. The
file name is the id; `order` is the activation (Experience) rank, lower first. The pointer
names an immutable cached package at `plugins/cached/<id>/<version>/<sha256>/`; the path is
derived, never stored, so it cannot disagree with the pointer.
"""

from dataclasses import dataclass
from typing import NewType

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.package.contracts import Sha256Digest
from backend_logic.plugins.package.version import SemVer

STARTED_DIRECTORY = "plugins/started"

# SHA-256 (hex) of the canonical list of active pointers; keys the boot blame record.
ActivationFingerprint = NewType("ActivationFingerprint", str)


@dataclass(frozen=True)
class ActivePointer:
    plugin_id: PluginId
    version: SemVer
    sha256: Sha256Digest
    order: int

    def cached_path(self) -> str:
        """Data-root-relative directory of the extracted package."""
        return f"plugins/cached/{self.plugin_id}/{self.version}/{self.sha256}"


@dataclass(frozen=True)
class InvalidPointer:
    plugin_id: PluginId
    message: str


@dataclass(frozen=True)
class Output:
    """`pointers` sorted by (order, plugin id); `ignored_files` are `*.json` entries of the
    started directory whose name is not `<plugin id>.json` or that are not regular files."""

    pointers: tuple[ActivePointer, ...]
    invalid: tuple[InvalidPointer, ...]
    ignored_files: tuple[str, ...]
    fingerprint: ActivationFingerprint
