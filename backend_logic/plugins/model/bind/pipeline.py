from collections.abc import Awaitable, Callable
from typing import Self

from ..contracts import Model
from ..ownership import AccessObserver, Binding
from .container import Container
from .service import BoundModel


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Binding) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def retain_scope(self) -> Self:
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Model service requires core operation binding")
        # Metadata is copied as values; the already captured resource scope is borrowed.
        # No admission/effects merely for binding an unused service on a hook context.
        self.container.scope = Binding(
            initial.plugin_id,
            initial.session_id,
            initial.turn_number,
            initial.operation_id,
            initial.model,
        )
        return self

    def bind_service(
        self, *, observer: AccessObserver, sleep: Callable[[float], Awaitable[None]]
    ) -> Self:
        if self.container.scope is None:
            raise RuntimeError("Model service requires retained operation scope")
        self.container.model = BoundModel(self.container.scope, observer=observer, sleep=sleep)
        return self

    def materialize(self) -> Model:
        if self.container.model is None:
            raise RuntimeError("Model service has not been bound")
        return self.container.model
