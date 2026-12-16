"""The boot blame record, `plugins/boot-blame.json`, written only by boot.

`{"fingerprint": str, "blamed": {<plugin id>: {"module": str, "error_type": str,
"location": str | null, "message": str}}}`. Blame applies while the activation fingerprint is
unchanged and accumulates across boot retries, so each retry excludes strictly more plugins
and the cycle ends. Any activation change gives blamed plugins a fresh chance.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from backend_logic.plugins.boot.pointers.contracts import ActivationFingerprint
from backend_logic.plugins.contracts import PluginId

BLAME_PATH = "plugins/boot-blame.json"


@dataclass(frozen=True)
class BlameEntry:
    module: str
    error_type: str
    location: str | None
    message: str


@dataclass(frozen=True)
class BlameRecord:
    fingerprint: ActivationFingerprint
    blamed: Mapping[PluginId, BlameEntry]
