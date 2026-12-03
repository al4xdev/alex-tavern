from collections.abc import Callable
from typing import Self

from backend_logic.presentation.contracts import OutputFilter
from backend_logic.roles.character.act.contracts import ModelCall
from backend_logic.roles.suggest.moves import run as suggesting
from backend_logic.roles.suggest.moves.contracts import Input as MovesInput
from backend_logic.storage.files import FileStore

from ...errors import SessionNotFoundError
from ...presentation.contracts import MoveSuggestion, SuggestionsPayload
from ...presentation.present import run as presenting
from ...presentation.present.contracts import Input as PresentInput
from ...state.load import run as loading
from .container import Container, Stage
from .contracts import Input, SuggestionsOutputHook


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
            raise RuntimeError(f"Suggest-actions step requires stage {stage}")

    def load(self, *, store: FileStore) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Suggest actions requires input")
        state = loading.run(initial.session_id, store=store).state
        if state is None:
            raise SessionNotFoundError(initial.session_id)
        self.container.state = state
        self.container.target_id = state.control.controlled_character_id
        self.container.stage = "loaded"
        return self

    async def generate(self, *, call: ModelCall) -> Self:
        self._require("loaded")
        initial, state, target_id = (
            self.container.input,
            self.container.state,
            self.container.target_id,
        )
        if initial is None or state is None or target_id is None:
            raise RuntimeError("Suggest actions requires loaded session state")
        turn_number = state.history.inputs[-1].turn_number if state.history.inputs else 0
        moves = await suggesting.run(
            MovesInput(
                scene=state.scene,
                characters=state.characters,
                target_id=target_id,
                history=state.history,
                output_tokens=initial.output_tokens,
                session_id=state.session_id,
                turn_number=turn_number,
                narrator_directives=state.narrator_directives,
                context_max=initial.context_max,
                max_sentences=initial.max_sentences,
                viewer_perspective=state.character_perspectives.get(target_id),
                dispositions=state.dispositions,
            ),
            call=call,
        )
        self.container.suggestions = [
            MoveSuggestion(item.speech, item.thought, item.action) for item in moves
        ]
        self.container.stage = "suggested"
        return self

    async def filter_output(self, *, hook: SuggestionsOutputHook | None) -> Self:
        self._require("suggested")
        state, target_id, suggestions = (
            self.container.state,
            self.container.target_id,
            self.container.suggestions,
        )
        if state is None or target_id is None or suggestions is None:
            raise RuntimeError("Suggest-actions filtering requires generated suggestions")
        if hook is not None:
            self.container.suggestions = await hook(list(suggestions), state, target_id)
        self.container.stage = "filtered"
        return self

    async def present(
        self,
        *,
        store: FileStore,
        output_filter: OutputFilter,
        new_operation_id: Callable[[], str],
    ) -> Self:
        self._require("filtered")
        state, suggestions = self.container.state, self.container.suggestions
        if state is None or suggestions is None:
            raise RuntimeError("Suggest-actions presentation requires filtered suggestions")
        presented = await presenting.run(
            PresentInput(
                state,
                "suggestions",
                SuggestionsPayload(suggestions),
                retain=True,
            ),
            store=store,
            output_filter=output_filter,
            new_operation_id=new_operation_id,
        )
        if not isinstance(presented, SuggestionsPayload):
            raise RuntimeError("Presentation output did not return SuggestionsPayload")
        self.container.output = presented
        self.container.stage = "presented"
        return self

    def materialize(self) -> SuggestionsPayload:
        self._require("presented")
        if self.container.output is None:
            raise RuntimeError("Suggest actions has not completed presentation")
        return self.container.output
