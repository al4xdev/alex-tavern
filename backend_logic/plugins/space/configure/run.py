from backend_logic.plugins.space.contracts import SpaceSetup
from backend_logic.plugins.space.host import install


def run(initial: SpaceSetup) -> None:
    """Configure plugin spaces for this process; the same setup again is a no-op."""
    install(initial)
