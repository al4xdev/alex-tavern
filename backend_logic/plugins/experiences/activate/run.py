from pathlib import Path

from backend_logic.plugins.environment.contracts import WheelInstaller
from backend_logic.plugins.space.host import SpaceHost
from backend_logic.plugins.store.lock import STORE_LOCK

from .contracts import ExperienceActivation, Input
from .pipeline import Pipe


def run(
    initial: Input,
    *,
    data_root: Path,
    catalog_root: Path,
    spaces: SpaceHost,
    environment: WheelInstaller,
) -> ExperienceActivation:
    """Make the stored Experience the whole active set for the next boot.

    ExperienceError when it is unknown or a plugin cannot be installed (packages cached by
    then stay cached; the active set is untouched). EnvironmentBuildError leaves the set
    untouched too. Takes effect after a restart.
    """
    with STORE_LOCK:
        # fmt: off
        return (
            Pipe.get(initial)
                .load(data_root=data_root)
                .read_catalog(catalog_root=catalog_root)
                    .resolve_plugins(data_root=data_root, catalog_root=catalog_root)
                        .plan_change(data_root=data_root)
                            .apply(data_root=data_root, spaces=spaces, environment=environment)
            .materialize()
        )
        # fmt: on
