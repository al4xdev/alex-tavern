from .contracts import Input, PluginManifest
from .pipeline import Pipe


def run(initial: Input) -> PluginManifest:
    """Decode and strictly admit a v2 plugin manifest."""
    return Pipe.get(initial).admit().materialize()
