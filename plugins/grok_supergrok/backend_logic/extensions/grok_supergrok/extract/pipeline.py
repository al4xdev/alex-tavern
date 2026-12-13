from copy import deepcopy
from typing import Self

from backend_logic.llm.response.extract.contracts import (
    ExtractedResponse,
    ExtractionError,
    ProviderContent,
    UsageDocument,
)
from backend_logic.llm.transport.envelope.contracts import JsonEnvelope
from backend_logic.llm.transport.envelope.contracts import Output as Envelope

from .container import Container


class Pipe:
    """Every rejection is the terminal `invalid_envelope`: the source raised a provider
    response error that the generation retry policy never retried."""

    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Envelope) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def require_completed(self) -> Self:
        envelope = self.container.input
        if not isinstance(envelope, JsonEnvelope) or not isinstance(envelope.value, dict):
            raise ExtractionError("invalid_envelope")
        document = envelope.value
        if (
            document.get("status") != "completed"
            or document.get("error")
            or document.get("incomplete_details")
        ):
            raise ExtractionError("invalid_envelope")
        self.container.document = document
        return self

    def read_text(self) -> Self:
        """Concatenate `output_text` parts of completed assistant messages, in order.

        Reasoning items are skipped; any other item, a refusal or non-text part, or a final
        text that is empty or blank is rejected. No partial text is promoted.
        """
        document = self.container.document
        if document is None:
            raise RuntimeError("SuperGrok text requires a completed response")
        output = document.get("output")
        if not isinstance(output, list):
            raise ExtractionError("invalid_envelope")
        texts: list[str] = []
        for item in output:
            if not isinstance(item, dict):
                raise ExtractionError("invalid_envelope")
            kind = item.get("type")
            if kind == "reasoning":
                continue
            if (
                kind != "message"
                or item.get("role") != "assistant"
                or item.get("status") != "completed"
            ):
                raise ExtractionError("invalid_envelope")
            content = item.get("content")
            if not isinstance(content, list):
                raise ExtractionError("invalid_envelope")
            for part in content:
                if not isinstance(part, dict) or part.get("type") != "output_text":
                    raise ExtractionError("invalid_envelope")
                text = part.get("text")
                if not isinstance(text, str):
                    raise ExtractionError("invalid_envelope")
                texts.append(text)
        joined = "".join(texts)
        if not joined.strip():
            raise ExtractionError("invalid_envelope")
        self.container.content = ProviderContent(joined)
        return self

    def read_usage(self) -> Self:
        document = self.container.document
        if document is None or self.container.content is None:
            raise RuntimeError("SuperGrok usage requires extracted text")
        usage = document.get("usage")
        self.container.usage = UsageDocument(deepcopy(usage)) if isinstance(usage, dict) else None
        self.container.usage_read = True
        return self

    def materialize(self) -> ExtractedResponse:
        if self.container.content is None or not self.container.usage_read:
            raise RuntimeError("SuperGrok extraction requires text and usage")
        # The source adapter reported no cache metrics: unavailable, never inferred.
        return ExtractedResponse(self.container.content, self.container.usage, None, None)
