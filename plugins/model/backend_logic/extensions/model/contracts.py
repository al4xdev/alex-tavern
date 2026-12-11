from dataclasses import dataclass
from typing import Literal

from backend_logic.storage.files import JsonValue


@dataclass(frozen=True, repr=False)
class Request:
    """One structured-JSON call, as external wire data the call admits.

    `messages` is the chat message list (`[{"role", "content"}, ...]`); `json_schema` is the
    native envelope `{"name", "schema", ...}` whose inner `schema` is checked locally against
    the response. The caller has already applied agency, viewer privacy and reference
    projection: no internal id, no controlled-character marker and no other character's
    private thought may be in `messages`. A valid JSON answer is not a world change,
    reader prose or an accepted role decision.

    `use_configured_language` False sends an explicit empty language (no language
    instruction); True uses the application language captured with the operation's binding.
    """

    messages: JsonValue
    json_schema: JsonValue
    max_tokens: int = 1024
    use_configured_language: bool = True


class ModelInputError(ValueError):
    """The call is refused before any access event or model call."""

    def __init__(self, code: Literal["scope", "turn", "budget", "messages", "schema"]) -> None:
        super().__init__("Invalid plugin model input: " + code)
        self.code = code


class ModelUnavailableError(RuntimeError):
    """No (or more than one) application runtime is serving in this process."""
