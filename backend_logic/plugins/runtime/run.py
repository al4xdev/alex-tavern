from .contracts import Input
from .pipeline import Pipe, PluginHost


def run(initial: Input) -> PluginHost:
    """Construct a PluginHost v2 ready for RuntimeState lifecycle."""
    return Pipe.get(initial).build().materialize()
