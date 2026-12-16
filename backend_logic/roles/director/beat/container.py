from dataclasses import dataclass
from typing import Literal

from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.roles.director.references.capture.contracts import References
from backend_logic.runtime.model.contracts import Input as ModelInput
from backend_logic.storage.files import JsonValue

from .contracts import DirectorBeatProposal, Input

type Stage = Literal["empty", "prepared", "called", "admitted"]


@dataclass(repr=False)
class Container:
    input: Input | None = None
    references: References | None = None
    forced_public: str | None = None
    request: ModelInput | None = None
    schema_def: JsonValue | None = None
    output: CallOutput | None = None
    proposal: DirectorBeatProposal | None = None
    stage: Stage = "empty"
