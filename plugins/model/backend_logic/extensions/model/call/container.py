from dataclasses import dataclass
from pathlib import Path

from backend_logic.extensions.scope import OperationScope

from backend_logic.llm.call.contracts import Output as CallOutput
from backend_logic.llm.request.contracts import PromptMessage, SchemaResponse
from backend_logic.plugins.contracts import PluginId
from backend_logic.runtime.application.contracts import ModelBinding
from backend_logic.runtime.model.contracts import Input as ModelInput

from ..contracts import Request


@dataclass(frozen=True, repr=False)
class Captured:
    """One operation's binding and the data root of the runtime it was captured from."""

    binding: ModelBinding
    data_root: Path


@dataclass(repr=False)
class Container:
    input: Request | None = None
    plugin_id: PluginId | None = None
    scope: OperationScope | None = None
    turn_number: int | None = None
    admitted: bool = False
    captured: Captured | None = None
    observed: bool = False
    messages: tuple[PromptMessage, ...] | None = None
    response: SchemaResponse | None = None
    call: ModelInput | None = None
    output: CallOutput | None = None
