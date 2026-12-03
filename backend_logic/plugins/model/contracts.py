from dataclasses import dataclass
from typing import Literal, Protocol

from backend_logic.storage.files import JsonValue


@dataclass(frozen=True, repr=False)
class Request:
    """External SDK wire data, not narrative/domain state. The call admits its shape.

    Caller has already respected agency, viewer privacy and reference projection.
    A schema/prompt is not proof of those properties. No generated output is a world
    mutation, public prose or accepted role decision merely because it is valid JSON.
    """

    messages: JsonValue
    json_schema: JsonValue
    max_tokens: int = 1024
    use_configured_language: bool = True


class Model(Protocol):
    async def call_json(self, initial: Request) -> JsonValue:
        """Return locally validated JSON of any root, not config/client/private CallOutput.

        Core binds this service to one operation's metadata/resources, before handing it
        to a model-capable hook. There is no current-host refresh or caller-supplied
        context bag. Binding is not session existence, lock, permission or agency proof.
        Errors/recoveries remain private core diagnostics, never an HTTP/logging DTO.
        Trusted Python introspection is not sandboxed. Callers must finish/cancel+await
        borrowed calls before runtime exit. This method owns no semantic repair loop.
        """
        ...


class ModelInputError(ValueError):
    def __init__(self, code: Literal["turn", "session", "budget", "messages", "schema"]) -> None:
        super().__init__("Invalid plugin model input: " + code)
        self.code = code
