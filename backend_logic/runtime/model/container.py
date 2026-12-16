from dataclasses import dataclass

from backend_logic.llm.call.contracts import Input as CallInput
from backend_logic.llm.call.contracts import Output

from ..application.contracts import ModelBinding
from .contracts import Input


@dataclass
class Container:
    input: Input | None = None
    binding: ModelBinding | None = None
    call: CallInput | None = None
    output: Output | None = None
