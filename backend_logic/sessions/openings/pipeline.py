from collections.abc import Callable
from typing import Self

from backend_logic.presentation.contracts import OutputFilter
from backend_logic.roles.director.openings import run as generating
from backend_logic.roles.director.openings.contracts import Input as OpeningInput
from backend_logic.roles.director.openings.contracts import ModelCall
from backend_logic.storage.files import FileStore

from ..errors import ConversationAlreadyStartedError, SessionNotFoundError
from ..presentation.contracts import OpeningSuggestionsPayload
from ..presentation.present import run as presenting
from ..presentation.present.contracts import Input as PresentInput
from ..state.load import run as loading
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

    def _require(self, stage: Stage) -> None:
        if self.container.stage != stage:
            raise RuntimeError(f"Suggest-openings step requires stage {stage}")

    def load_and_check(self, *, store: FileStore) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Suggest openings requires input")
        state = loading.run(initial.session_id, store=store).state
        if state is None:
            raise SessionNotFoundError(initial.session_id)
        if state.history.inputs:
            raise ConversationAlreadyStartedError()
        self.container.state = state
        self.container.stage = "loaded"
        return self

    async def generate(self, *, call: ModelCall) -> Self:
        self._require("loaded")
        initial, state = self.container.input, self.container.state
        if initial is None or state is None:
            raise RuntimeError("Suggest openings requires loaded session state")
        self.container.suggestions = await generating.run(
            OpeningInput(
                state.scene,
                state.narrator_directives,
                state.session_id,
                initial.output_tokens,
            ),
            call=call,
        )
        self.container.stage = "generated"
        return self

    async def present(
        self,
        *,
        store: FileStore,
        output_filter: OutputFilter,
        new_operation_id: Callable[[], str],
    ) -> Self:
        self._require("generated")
        state, suggestions = self.container.state, self.container.suggestions
        if state is None or suggestions is None:
            raise RuntimeError("Suggest-openings presentation requires generated suggestions")
        presented = await presenting.run(
            PresentInput(
                state,
                "opening-suggestions",
                OpeningSuggestionsPayload(suggestions),
                retain=True,
            ),
            store=store,
            output_filter=output_filter,
            new_operation_id=new_operation_id,
        )
        if not isinstance(presented, OpeningSuggestionsPayload):
            raise RuntimeError("Presentation output did not return OpeningSuggestionsPayload")
        self.container.output = presented
        self.container.stage = "presented"
        return self

    def materialize(self) -> OpeningSuggestionsPayload:
        self._require("presented")
        if self.container.output is None:
            raise RuntimeError("Suggest openings has not completed presentation")
        return self.container.output
