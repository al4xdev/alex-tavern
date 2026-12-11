from pathlib import Path

from backend_logic.plugins.environment.contracts import EnvironmentReport, Input, WheelInstaller

from .pipeline import Pipe


def run(initial: Input, *, data_root: Path, installer: WheelInstaller) -> EnvironmentReport:
    """Make `plugins/environment/` hold exactly the wheels of `initial`'s requirements.

    Raises EnvironmentBuildError (from the installer) with the published environment intact.
    """
    # fmt: off
    pipe = (
        Pipe.get(initial)
            .fingerprint()
                .read_current(data_root=data_root)
    )
    if pipe.is_current():
        return pipe.materialize()
    return (
        pipe.build(data_root=data_root, installer=installer)
            .publish(data_root=data_root)
        .materialize()
    )
    # fmt: on
