from backend_logic.roles.director.local.capture.contracts import LocalContext

from .contracts import Window
from .pipeline import Pipe


def run(initial: LocalContext) -> Window:
    return Pipe.get(initial).copy_history().retain_events().materialize()
