from pathlib import Path

from backend_logic.plugins.boot.pointers.run import run as read_pointers
from backend_logic.plugins.environment.contracts import EnvironmentReport, WheelInstaller
from backend_logic.plugins.environment.contracts import Input as EnvironmentInput
from backend_logic.plugins.environment.rebuild.run import run as rebuild
from backend_logic.plugins.store.cached.run import run as cached
from backend_logic.plugins.store.lock import STORE_LOCK
from backend_logic.plugins.store.selection import requirements


def run(initial: Path, *, installer: WheelInstaller) -> EnvironmentReport:
    """Rebuild the plugin environment for the persisted active set under the data root."""
    with STORE_LOCK:
        wanted = requirements(cached(initial), read_pointers(initial).pointers)
        return rebuild(
            EnvironmentInput(requirements=wanted), data_root=initial, installer=installer
        )
