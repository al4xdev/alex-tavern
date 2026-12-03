"""One startup owner calls before traffic; not a concurrent plugin mutation endpoint."""

from collections.abc import Callable
from datetime import datetime

from backend_logic.storage.files import FileStore

from .contracts import BootstrapResultError, ExperienceId, Installer, Output, Reporter
from .pipeline import Pipe


def run(
    initial: FileStore, *, installer: Installer, reporter: Reporter, now: Callable[[], datetime]
) -> Output:
    pipe = Pipe.get(initial.root).read_marker(store=initial, relative_path="plugins/bootstrap.json")
    if pipe.container.marker_present is None:
        raise RuntimeError("Experience bootstrap requires completed marker observation")
    if pipe.container.marker_present:
        return pipe.observe_existing().materialize()
    try:
        # fmt: off
        (
            pipe
                .sync_hub(installer=installer, force=True)
                    .activate(installer=installer, experience_id=ExperienceId("before_the_war"))
                        .rebuild_environment(installer=installer)
        )
        # fmt: on
    except Exception as error:
        return pipe.defer(error=error, reporter=reporter).materialize()
    # fmt: off
    (
        pipe
            .prepare_marker(now=now)
                .publish_marker(store=initial)
    )
    # fmt: on
    try:
        return pipe.materialize()
    except Exception as error:
        if pipe.container.receipt is None:
            raise
        raise BootstrapResultError(pipe.container.receipt) from error
