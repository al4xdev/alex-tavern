from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.package.contracts import PackageEntry, PackageTree, PluginManifest


@dataclass
class Container:
    input: Path | None = None
    manifest: PluginManifest | None = None
    entries: tuple[PackageEntry, ...] | None = None
    tree: PackageTree | None = None
    compiled: bool = False
