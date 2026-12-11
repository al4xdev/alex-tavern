from pathlib import Path

from backend_logic.plugins.environment.contracts import WheelInstaller
from backend_logic.plugins.space.host import SpaceHost
from backend_logic.plugins.store.contracts import Applied, Change
from backend_logic.plugins.store.lock import STORE_LOCK

from .pipeline import Pipe


def run(
    initial: Change, *, data_root: Path, spaces: SpaceHost, environment: WheelInstaller
) -> Applied:
    """Apply an activation change for the next boot; nothing is loaded into this process.

    The environment for the resulting set is built first (EnvironmentBuildError: nothing
    changed). If writing pointers or configs then fails, the touched files and configs and
    the previous environment are restored before the error propagates.
    """
    with STORE_LOCK:
        # fmt: off
        pipe = (
            Pipe.get(initial)
                .snapshot(data_root=data_root, spaces=spaces)
                    .plan_set()
                        .build_environment(data_root=data_root, environment=environment)
        )
        try:
            (
                pipe.write_pointers(data_root=data_root)
                    .write_configs(spaces=spaces)
            )
        except BaseException:
            pipe.roll_back(data_root=data_root, spaces=spaces, environment=environment)
            raise
        return (
            pipe.journal(data_root=data_root)
            .materialize()
        )
        # fmt: on
