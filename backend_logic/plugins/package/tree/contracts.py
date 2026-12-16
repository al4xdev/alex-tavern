from dataclasses import dataclass

from backend_logic.plugins.package.contracts import PackageEntry, PluginManifest


@dataclass(frozen=True)
class Input:
    """Raw entries from a directory walk or an archive listing, plus the decoded manifest."""

    manifest: PluginManifest
    entries: tuple[PackageEntry, ...]
