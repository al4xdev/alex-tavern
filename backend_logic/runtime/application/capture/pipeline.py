from typing import Self

from ...config.active.request.run import run as snapshot_request
from ..contracts import ModelBinding, RuntimeState, RuntimeUnavailableError
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: RuntimeState) -> Self:
        pipe = cls()
        pipe.container.runtime = initial
        return pipe

    def snapshot(self) -> Self:
        runtime = self.container.runtime
        if runtime is None:
            raise RuntimeError("Runtime capture requires owner")
        if not runtime.lifetime.available or runtime.client.is_closed:
            raise RuntimeUnavailableError()
        self.container.source = runtime.current
        self.container.defaults = snapshot_request(self.container.source.active)
        return self

    def materialize(self) -> ModelBinding:
        runtime, defaults = self.container.runtime, self.container.defaults
        source = self.container.source
        if runtime is None or defaults is None or source is None:
            raise RuntimeError("Runtime capture requires detached defaults")
        return ModelBinding(
            defaults, source.registry, runtime.client, runtime.sink, runtime.lifetime
        )
