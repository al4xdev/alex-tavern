from collections.abc import Callable
from typing import Self

from backend_logic.presentation.contracts import OutputFilter
from backend_logic.storage.files import FileStore
from backend_logic.storage.wire import Fields

from ...errors import PresentationUnavailableError, SessionNotFoundError
from ...state.load import run as loading
from ..contracts import RetainablePayload, decode_payload, validate_presentation_document
from ..present import run as presenting
from ..present.contracts import Input as PresentInput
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
            raise RuntimeError(f"Presentation-retry step requires stage {stage}")

    def load_session(self, *, store: FileStore) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Presentation retry requires input")
        state = loading.run(initial.session_id, store=store).state
        if state is None:
            raise SessionNotFoundError(initial.session_id)
        self.container.state = state
        self.container.stage = "loaded"
        return self

    def verify_retained(self, *, store: FileStore) -> Self:
        self._require("loaded")
        initial, state = self.container.input, self.container.state
        if initial is None or state is None:
            raise RuntimeError("Presentation verification requires loaded state")
        try:
            raw = store.read_json(f"sessions/{initial.session_id}/presentation.json")
        except FileNotFoundError as error:
            raise PresentationUnavailableError(
                "No retained presentation for this operation"
            ) from error
        document = validate_presentation_document(raw)
        operations = document.get("operations")
        if not isinstance(operations, dict) or initial.operation not in operations:
            raise PresentationUnavailableError("No retained presentation for this operation")
        entry = Fields(
            operations[initial.operation],
            f"operations.{initial.operation}",
            ("operation_id", "revision", "viewer_id", "payload"),
        )
        if (
            entry.string("operation_id") != initial.operation_id
            or entry.integer("revision") != state.revision
            or entry.string("viewer_id") != state.control.controlled_character_id
        ):
            raise PresentationUnavailableError("Presentation superseded; reload the session")
        self.container.payload = decode_payload(initial.operation, entry.value("payload"))
        self.container.stage = "verified"
        return self

    async def present(
        self, *, store: FileStore, output_filter: OutputFilter, new_operation_id: Callable[[], str]
    ) -> Self:
        self._require("verified")
        initial, state, payload = (
            self.container.input,
            self.container.state,
            self.container.payload,
        )
        if initial is None or state is None or payload is None:
            raise RuntimeError("Presentation retry requires verified payload")
        self.container.output = await presenting.run(
            PresentInput(
                state,
                initial.operation,
                payload,
                retain=False,
                operation_id=initial.operation_id,
            ),
            store=store,
            output_filter=output_filter,
            new_operation_id=new_operation_id,
        )
        self.container.stage = "presented"
        return self

    def materialize(self) -> RetainablePayload:
        self._require("presented")
        if self.container.output is None:
            raise RuntimeError("Presentation retry has not completed")
        return self.container.output
