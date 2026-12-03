from dataclasses import dataclass, field
from typing import Literal

from backend_logic.runtime.config.providers.contracts import ProviderId, TokenCount
from backend_logic.storage.files import JsonValue

from ....request.contracts import (
    AbsoluteEndpoint,
    ClientRelativeEndpoint,
    PromptMessage,
    RequestBody,
    ResponseContract,
)
from ....target.contracts import ApiBase, ModelName


@dataclass(frozen=True, repr=False)
class Input:
    # The persisted line's "request" object (or an archived copy): unadmitted JSON.
    document: JsonValue


@dataclass(frozen=True, repr=False)
class RecordedRequest:
    """Re-admitted shape of a version-1 request object; NOT proof of provenance.

    Body/messages are the sanitized evidence values. Response schemas are decoded
    again through the structured/schema-envelope owners, so a definition that the
    current core no longer supports fails here instead of being ignored.
    """

    provider: ProviderId
    model: ModelName
    api_base: ApiBase
    thinking_enabled: bool
    destination: AbsoluteEndpoint | ClientRelativeEndpoint
    messages: tuple[PromptMessage, ...] = field(repr=False)
    body: RequestBody = field(repr=False)
    output_tokens: TokenCount
    envelope: Literal["json", "sse"]
    response: ResponseContract = field(repr=False)


class RecordedRequestError(ValueError):
    def __init__(self) -> None:
        super().__init__("Recorded production request is incomplete or invalid")
