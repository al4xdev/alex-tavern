from dataclasses import dataclass

from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.package.contracts import Sha256Digest
from backend_logic.plugins.package.version import SemVer


@dataclass(frozen=True)
class Input:
    """A bundled release: the newest matching `version` (any when None); `sha256` pins one
    exact release that the caller reviewed earlier."""

    plugin_id: PluginId
    version: SemVer | None
    sha256: Sha256Digest | None
