from .contracts import Input
from .pipeline import HookRegistry, Pipe


def run(initial: Input) -> HookRegistry:
    """Create a fresh typed HookRegistry bound to an optional failure callback."""
    return Pipe.get(initial).build().materialize()
