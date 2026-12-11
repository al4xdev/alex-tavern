from dataclasses import dataclass
from pathlib import Path

from backend_logic.plugins.contracts import PluginId

from .contracts import ActivationFingerprint, ActivePointer, InvalidPointer


@dataclass
class Container:
    input: Path | None = None
    candidates: tuple[PluginId, ...] | None = None
    ignored_files: tuple[str, ...] | None = None
    pointers: tuple[ActivePointer, ...] | None = None
    invalid: tuple[InvalidPointer, ...] | None = None
    fingerprint: ActivationFingerprint | None = None
