from backend_logic.plugins.inject.finder.contracts import InstalledInjection

from .contracts import Output
from .pipeline import Pipe


def run(initial: InstalledInjection) -> Output:
    """Import every planned module in plan order; stop at the first failure and blame it."""
    pipe = Pipe.get(initial).list_modules().import_modules()
    if pipe.container.error is not None:
        pipe.blame()
    return pipe.materialize()
