from _thread import RLock

from backend_logic.storage.files import FileStore

from ..providers.contracts import Registry
from ..save.contracts import ConfigResultError
from .contracts import Found, Missing, Output
from .pipeline import Pipe


def run(initial: FileStore, *, registry: Registry, lock: RLock) -> Output:
    with lock:
        pipe = Pipe.get(initial).read_current(relative_path="config.json")
        if isinstance(pipe.container.read, Found):
            pipe.decode_current(registry=registry)
        elif isinstance(pipe.container.read, Missing):
            pipe.prepare_defaults(registry=registry).publish_defaults(registry=registry, lock=lock)
        else:
            raise RuntimeError("config load requires completed read outcome")
        try:
            return pipe.materialize()
        except Exception as error:
            if pipe.container.created is None:
                raise
            raise ConfigResultError(pipe.container.created.receipt) from error
