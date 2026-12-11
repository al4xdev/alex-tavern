from collections.abc import Callable
from datetime import datetime

from backend_logic.storage.files import FileStore

from ..experience.contracts import Output, Reporter
from ..experience.run import run as bootstrap_experience
from .contracts import Input, Resources
from .installer import CatalogInstaller


def run(
    initial: Input,
    *,
    resources: Resources,
    reporter: Reporter,
    now: Callable[[], datetime],
) -> Output:
    """First start over the bundled catalog: activate the default Experience once.

    The boot child runs this before the plugin boot, as the original ran its first-start
    Experience before loading plugins, so the very first process serves the Experience.
    """
    return bootstrap_experience(
        FileStore(initial.data_root),
        installer=CatalogInstaller(
            data_root=initial.data_root,
            catalog_root=initial.catalog_root,
            spaces=resources.spaces,
            environment=resources.environment,
        ),
        reporter=reporter,
        now=now,
    )
