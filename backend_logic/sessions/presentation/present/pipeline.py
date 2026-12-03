from collections.abc import Callable
from copy import deepcopy
from typing import Self

from backend_logic.presentation.contracts import OutputContext, OutputFilter, OutputTexts
from backend_logic.storage.files import FileStore

from ..contracts import (
    MoveSuggestion,
    OpeningSuggestionsPayload,
    RetainablePayload,
    SuggestionsPayload,
)
from ..retain import run as retaining
from ..retain.contracts import Input as RetainInput
from .container import Container, Stage
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    @property
    def operation_id(self) -> str:
        if self.container.operation_id is None:
            raise RuntimeError("Operation identity has not been assigned")
        return self.container.operation_id

    def _require(self, stage: Stage) -> None:
        if self.container.stage != stage:
            raise RuntimeError(f"Presentation-output step requires stage {stage}")

    def assign_operation_id(self, *, new_operation_id: Callable[[], str]) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Presentation output requires input")
        self.container.operation_id = initial.operation_id or new_operation_id()
        self.container.stage = "identified"
        return self

    def retain(self, *, store: FileStore) -> Self:
        self._require("identified")
        initial, op_id = self.container.input, self.container.operation_id
        if initial is None or op_id is None:
            raise RuntimeError("Presentation retention requires an assigned operation id")
        retaining.run(
            RetainInput(
                initial.state.session_id,
                initial.operation,
                op_id,
                initial.state.revision,
                initial.state.control.controlled_character_id,
                initial.payload,
            ),
            store=store,
        )
        return self

    def select_texts(self) -> Self:
        self._require("identified")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Presentation text selection requires input")
        texts: dict[str, str] = {}
        payload = initial.payload
        if isinstance(payload, SuggestionsPayload):
            for index, entry in enumerate(payload.suggestions):
                texts[f"suggestions/{index}/speech"] = entry.speech
                texts[f"suggestions/{index}/thought"] = entry.thought
                texts[f"suggestions/{index}/action"] = entry.action
        else:
            for index, text in enumerate(payload.suggestions):
                texts[f"suggestions/{index}"] = text
        self.container.selected = OutputTexts(
            initial.operation, initial.state.control.controlled_character_id, texts
        )
        self.container.stage = "selected"
        return self

    async def transform(self, *, output_filter: OutputFilter) -> Self:
        self._require("selected")
        initial, op_id, selected = (
            self.container.input,
            self.container.operation_id,
            self.container.selected,
        )
        if initial is None or op_id is None or selected is None:
            raise RuntimeError("Presentation transformation requires selected texts")
        context = OutputContext(
            initial.state,
            max(1, initial.state.history.current_turn_number),
            op_id,
        )
        self.container.transformed = await output_filter.filter(deepcopy(selected), context=context)
        self.container.stage = "transformed"
        return self

    def render(self) -> Self:
        self._require("transformed")
        initial, selected, transformed = (
            self.container.input,
            self.container.selected,
            self.container.transformed,
        )
        if initial is None or selected is None or transformed is None:
            raise RuntimeError("Presentation rendering requires transformation and baseline")
        selected.validate_transform(transformed)
        payload = initial.payload
        rendered: RetainablePayload
        if isinstance(payload, SuggestionsPayload):
            rendered = SuggestionsPayload(
                [
                    MoveSuggestion(
                        speech=transformed.texts[f"suggestions/{index}/speech"],
                        thought=transformed.texts[f"suggestions/{index}/thought"],
                        action=transformed.texts[f"suggestions/{index}/action"],
                    )
                    for index in range(len(payload.suggestions))
                ]
            )
        else:
            rendered = OpeningSuggestionsPayload(
                [
                    transformed.texts[f"suggestions/{index}"]
                    for index in range(len(payload.suggestions))
                ]
            )
        self.container.output = rendered
        self.container.stage = "rendered"
        return self

    def materialize(self) -> RetainablePayload:
        self._require("rendered")
        if self.container.output is None:
            raise RuntimeError("Presentation output has not completed rendering")
        return self.container.output
