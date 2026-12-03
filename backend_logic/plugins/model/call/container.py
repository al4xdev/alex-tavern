from dataclasses import dataclass

from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.llm.request.contracts import PromptMessage, SchemaResponse
from backend_logic.runtime.model.contracts import Input as ModelInput

from ..contracts import Request
from ..ownership import Binding


@dataclass(repr=False)
class Container:
    input: Request | None = None
    binding: Binding | None = None
    admitted: bool = False
    observed: bool = False
    messages: tuple[PromptMessage, ...] | None = None
    response: SchemaResponse | None = None
    call: ModelInput | None = None
    output: CallOutput | None = None
