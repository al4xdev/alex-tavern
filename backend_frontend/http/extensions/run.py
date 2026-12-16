from .contracts import PluginRouter


def run() -> tuple[PluginRouter, ...]:
    """Plugin router seam: the core contributes none; plugins wrap this run to add theirs."""
    return ()
