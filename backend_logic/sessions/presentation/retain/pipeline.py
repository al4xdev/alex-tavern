from typing import Self

from backend_logic.storage.files import FileStore, JsonValue

from ..contracts import encode_payload, validate_presentation_document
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
            raise RuntimeError(f"Presentation-retain step requires stage {stage}")

    def load_or_init(self, *, store: FileStore) -> Self:
        self._require("empty")
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Presentation retention requires input")
        relative = f"sessions/{initial.session_id}/presentation.json"
        try:
            raw = store.read_json(relative)
        except FileNotFoundError:
            document: dict[str, JsonValue] = {"schema_version": 1, "operations": {}}
        else:
            document = validate_presentation_document(raw)
        self.container.document = document
        self.container.stage = "loaded"
        return self

    def upsert_operation(self) -> Self:
        self._require("loaded")
        initial, document = self.container.input, self.container.document
        if initial is None or document is None:
            raise RuntimeError("Presentation upsert requires loaded document")
        operations = document.get("operations")
        if not isinstance(operations, dict):
            raise ValueError("Presentation operations must be an object")
        operations[initial.operation] = {
            "operation_id": initial.operation_id,
            "revision": initial.revision,
            "viewer_id": initial.viewer_id,
            "payload": encode_payload(initial.payload),
        }
        self.container.stage = "updated"
        return self

    def write(self, *, store: FileStore) -> Self:
        self._require("updated")
        initial, document = self.container.input, self.container.document
        if initial is None or document is None:
            raise RuntimeError("Presentation write requires updated document")
        store.write_json(f"sessions/{initial.session_id}/presentation.json", document)
        self.container.stage = "written"
        return self

    def materialize(self) -> None:
        self._require("written")
