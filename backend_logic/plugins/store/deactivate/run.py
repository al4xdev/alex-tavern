from pathlib import Path

from backend_logic.plugins.boot.pointers.contracts import STARTED_DIRECTORY
from backend_logic.plugins.contracts import PluginId
from backend_logic.plugins.environment.contracts import WheelInstaller
from backend_logic.plugins.space.host import SpaceHost
from backend_logic.plugins.store.activation.run import run as apply_change
from backend_logic.plugins.store.cached.run import run as cached
from backend_logic.plugins.store.contracts import Change
from backend_logic.plugins.store.lock import STORE_LOCK
from backend_logic.storage.files import FileStore

from .contracts import Deactivated


def run(
    initial: PluginId, *, data_root: Path, spaces: SpaceHost, environment: WheelInstaller
) -> Deactivated:
    """Remove the plugin's activation pointer (also an unreadable one) for the next boot.

    The environment is rebuilt for the remaining set either way, as in the original.
    """
    with STORE_LOCK:
        exists = FileStore(data_root).path(f"{STARTED_DIRECTORY}/{initial}.json").exists()
        applied = apply_change(
            Change(
                write=(),
                remove=(initial,) if exists else (),
                configs={},
                installations=cached(data_root),
            ),
            data_root=data_root,
            spaces=spaces,
            environment=environment,
        )
        return Deactivated(changed=bool(applied.removed), applied=applied)
