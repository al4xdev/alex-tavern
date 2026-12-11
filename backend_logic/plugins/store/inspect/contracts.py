from dataclasses import dataclass

from backend_logic.plugins.package.contracts import PluginManifest, Sha256Digest


@dataclass(frozen=True)
class Inspected:
    """The manifest and archive digest of a ZIP that admits; nothing was installed."""

    manifest: PluginManifest
    sha256: Sha256Digest
