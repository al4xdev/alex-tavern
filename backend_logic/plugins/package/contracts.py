"""Admitted Plugins 2 packages (plugins2.md section 2).

`PluginManifest` is the decoded `plugin.json` (schema_version 2) after strict admission;
`AdmittedPackage` adds the classified package tree. Raw JSON never leaves admission.
"""

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal, NewType

from backend_logic.plugins.contracts import PluginId

from .version import SemVer, VersionConstraint

# A plugin's namespace names its generated modules (`P.run__wrap__<namespace>`).
Namespace = NewType("Namespace", str)
# A dotted package below `backend_logic.` or `backend_frontend.`, validated as identifiers.
ModuleName = NewType("ModuleName", str)
# Lowercase hexadecimal SHA-256 of an archive's bytes.
Sha256Digest = NewType("Sha256Digest", str)

type Application = Literal["backend_logic", "backend_frontend"]
type OnError = Literal["abort", "fallback"]
type Permission = Literal[
    "model.call",
    "network",
    "storage.write",
    "config.read",
    "config.write",
    "session.state.write",
    "provider.register",
    "routes",
    "commands",
    "frontend.dom.mount",
    "frontend.provider.register",
    "frontend.action.register",
    "frontend.command-renderer.register",
    "frontend.app.register",
    "unsafe",
]


class PackageError(ValueError):
    """The package does not implement the current plugin contract; the message says why."""


@dataclass(frozen=True)
class Requirement:
    plugin_id: PluginId
    constraint: VersionConstraint


@dataclass(frozen=True)
class OrderHints:
    """Soft edges: `before` plugins come later in plan order, `after` plugins earlier.

    Plan order is inner-to-outer for wrappers of one target, so `before: [x]` makes this
    plugin's wrapper inner relative to x's.
    """

    before: tuple[PluginId, ...]
    after: tuple[PluginId, ...]


@dataclass(frozen=True)
class AddInjection:
    target: ModuleName
    mode: Literal["add"] = field(default="add", init=False)


@dataclass(frozen=True)
class OverrideInjection:
    target: ModuleName
    mode: Literal["override"] = field(default="override", init=False)


@dataclass(frozen=True)
class WrapInjection:
    target: ModuleName
    on_error: OnError
    mode: Literal["wrap"] = field(default="wrap", init=False)


type Injection = AddInjection | OverrideInjection | WrapInjection


@dataclass(frozen=True)
class SettingLabel:
    en: str
    pt_br: str | None


@dataclass(frozen=True)
class BooleanSetting:
    key: str
    label: SettingLabel
    default: bool


@dataclass(frozen=True)
class FrontendEntry:
    """Package-relative ES module (under `frontend/`) exporting `activate(sdk)`."""

    entry: PurePosixPath


@dataclass(frozen=True)
class PluginManifest:
    schema_version: Literal[2]
    plugin_id: PluginId
    namespace: Namespace
    name: str
    description: str
    license: str
    version: SemVer
    authors: tuple[str, ...]
    requires: tuple[Requirement, ...]
    order: OrderHints
    permissions: tuple[Permission, ...]
    injections: tuple[Injection, ...]
    settings: tuple[BooleanSetting, ...]
    frontend: FrontendEntry | None
    python_dependencies: tuple[str, ...]


@dataclass(frozen=True)
class AddFiles:
    """`directory` (package-relative) is the whole added package; it has `__init__.py`."""

    injection: AddInjection
    directory: PurePosixPath
    python_files: tuple[PurePosixPath, ...]


@dataclass(frozen=True)
class OverrideFiles:
    """Module names (without `.py`) directly inside `directory` that shadow the target's."""

    injection: OverrideInjection
    directory: PurePosixPath
    modules: tuple[str, ...]


@dataclass(frozen=True)
class WrapFile:
    injection: WrapInjection
    wrap_file: PurePosixPath


type InjectionFiles = AddFiles | OverrideFiles | WrapFile

type EntryKind = Literal["file", "directory", "symlink", "other"]


@dataclass(frozen=True)
class PackageEntry:
    """One raw tree entry as listed by a directory walk or an archive, before validation."""

    name: str
    kind: EntryKind


@dataclass(frozen=True)
class PackageTree:
    """Validated package files (sorted, `__pycache__` excluded) and their injection roles."""

    files: tuple[PurePosixPath, ...]
    injections: tuple[InjectionFiles, ...]


@dataclass(frozen=True)
class AdmittedPackage:
    """A package directory that passed manifest, tree and syntax admission.

    `root` is absolute. Admission does not prove targets exist in core; planning does.
    """

    root: Path
    manifest: PluginManifest
    tree: PackageTree


@dataclass(frozen=True, repr=False)
class PackedPackage:
    archive: bytes
    sha256: Sha256Digest
