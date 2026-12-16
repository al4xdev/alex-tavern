from ..contracts import ModelBinding, RuntimeState
from .pipeline import Pipe


def run(initial: RuntimeState) -> ModelBinding:
    with initial.config_lock:
        return Pipe.get(initial).snapshot().materialize()
