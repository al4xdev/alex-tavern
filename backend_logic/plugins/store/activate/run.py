from pathlib import Path

from backend_logic.plugins.boot.pointers.contracts import ActivePointer
from backend_logic.plugins.boot.pointers.run import run as read_pointers
from backend_logic.plugins.environment.contracts import WheelInstaller
from backend_logic.plugins.space.host import SpaceHost
from backend_logic.plugins.store.activation.run import run as apply_change
from backend_logic.plugins.store.cached.run import run as cached
from backend_logic.plugins.store.contracts import Change
from backend_logic.plugins.store.lock import STORE_LOCK
from backend_logic.plugins.store.selection import select

from .contracts import Activated, Input


def run(
    initial: Input, *, data_root: Path, spaces: SpaceHost, environment: WheelInstaller
) -> Activated:
    """Point one plugin at a cached installation (original `switch_activation`).

    An already active plugin keeps its `order` (its Experience rank); a newly active one gets
    0. StoreError when nothing cached matches; EnvironmentBuildError leaves it unchanged.
    """
    with STORE_LOCK:
        installations = cached(data_root)
        selected = select(
            installations, initial.plugin_id, version=initial.version, sha256=initial.sha256
        )
        previous = next(
            (p for p in read_pointers(data_root).pointers if p.plugin_id == initial.plugin_id),
            None,
        )
        pointer = ActivePointer(
            plugin_id=initial.plugin_id,
            version=selected.manifest.version,
            sha256=selected.sha256,
            order=previous.order if previous is not None else 0,
        )
        applied = apply_change(
            Change(write=(pointer,), remove=(), configs={}, installations=installations),
            data_root=data_root,
            spaces=spaces,
            environment=environment,
        )
        return Activated(pointer=pointer, applied=applied)
