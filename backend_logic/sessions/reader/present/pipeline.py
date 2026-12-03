from copy import deepcopy
from typing import Self

from backend_logic.presentation.contracts import OutputContext, OutputFilter, OutputTexts

from ..contracts import ReaderState
from .container import Container


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: ReaderState) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def select_texts(self) -> Self:
        if self.container.input is None:
            raise RuntimeError("State presentation requires projected state")
        self.container.prepared = deepcopy(self.container.input)
        self.container.selected = OutputTexts(
            "state",
            self.container.input.viewer.routing_id,
            {
                f"history/{index}/content": record.content
                for index, record in enumerate(self.container.input.history)
            },
        )
        return self

    async def transform(self, *, output_filter: OutputFilter, context: OutputContext) -> Self:
        if self.container.selected is None:
            raise RuntimeError("State transformation requires selected texts")
        # Preserve a host-owned baseline even if a trusted adapter mutates its argument.
        self.container.transformed = await output_filter.filter(
            deepcopy(self.container.selected), context=context
        )
        return self

    def render(self) -> Self:
        if (
            self.container.selected is None
            or self.container.transformed is None
            or self.container.prepared is None
        ):
            raise RuntimeError("State rendering requires transformation and baseline")
        self.container.selected.validate_transform(self.container.transformed)
        for index, record in enumerate(self.container.prepared.history):
            record.content = self.container.transformed.texts[f"history/{index}/content"]
        self.container.output = self.container.prepared
        return self

    def materialize(self) -> ReaderState:
        if self.container.output is None or self.container.transformed is None:
            raise RuntimeError("State presentation requires completed rendering")
        return self.container.output
