from dataclasses import dataclass

from backend_logic.plugins.boot.pointers.contracts import ActivationFingerprint
from backend_logic.plugins.inject.load.contracts import ImportBlamed


@dataclass(frozen=True)
class Input:
    fingerprint: ActivationFingerprint
    blame: ImportBlamed
