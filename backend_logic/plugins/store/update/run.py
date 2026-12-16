from pathlib import Path

from backend_logic.plugins.boot.pointers.run import run as read_pointers
from backend_logic.plugins.catalog.plugins.run import run as read_releases
from backend_logic.plugins.environment.contracts import WheelInstaller
from backend_logic.plugins.space.host import SpaceHost
from backend_logic.plugins.store.activate.contracts import Input as ActivateInput
from backend_logic.plugins.store.activate.run import run as activate
from backend_logic.plugins.store.cached.run import run as cached
from backend_logic.plugins.store.contracts import StoreError
from backend_logic.plugins.store.curated.contracts import Input as CuratedInput
from backend_logic.plugins.store.curated.run import run as install_curated
from backend_logic.plugins.store.lock import STORE_LOCK
from backend_logic.plugins.store.selection import newest_first

from .contracts import Input, Updated


def run(
    initial: Input,
    *,
    data_root: Path,
    catalog_root: Path,
    spaces: SpaceHost,
    environment: WheelInstaller,
) -> Updated:
    """Install one exact reviewed bundled release, then activate it (original `update_curated`).

    Refused (StoreError) when the release left the catalog, nothing of the plugin is
    installed, the release is older than the active (else newest cached) one, or it reuses
    that version with another digest.
    """
    with STORE_LOCK:
        if not any(
            release.manifest.plugin_id == initial.plugin_id
            and str(release.manifest.version) == str(initial.version)
            and release.sha256 == initial.sha256
            for release in read_releases(catalog_root)
        ):
            raise StoreError("Requested curated release is no longer in the bundled catalog")
        own = [item for item in cached(data_root) if item.manifest.plugin_id == initial.plugin_id]
        if not own:
            raise StoreError("Curated update requires an installed plugin")
        pointers = read_pointers(data_root).pointers
        active = next((item for item in own if any(item.points_to(p) for p in pointers)), None)
        reference = active if active is not None else newest_first(own)[0]
        relation = initial.version.compare(reference.manifest.version)
        if relation < 0:
            raise StoreError("Curated update cannot downgrade the active release")
        if relation == 0 and reference.sha256 != initial.sha256:
            raise StoreError("Curated release conflicts with the installed version hash")
        already = any(
            str(item.manifest.version) == str(initial.version) and item.sha256 == initial.sha256
            for item in own
        )
        installed = (
            None
            if already
            else install_curated(
                CuratedInput(initial.plugin_id, initial.version, initial.sha256),
                data_root=data_root,
                catalog_root=catalog_root,
            )
        )
        activated = activate(
            ActivateInput(initial.plugin_id, initial.version, initial.sha256),
            data_root=data_root,
            spaces=spaces,
            environment=environment,
        )
        return Updated(installed=installed, activated=activated)
