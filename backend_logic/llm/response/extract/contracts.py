from dataclasses import dataclass, field
from typing import Literal, NewType, Protocol

from backend_logic.runtime.config.providers.contracts import ProviderId, TokenCount
from backend_logic.storage.files import JsonValue

from ...transport.envelope.contracts import Output as Envelope

ProviderContent = NewType("ProviderContent", str)
UsageDocument = NewType("UsageDocument", dict[str, JsonValue])


@dataclass(frozen=True)
class Input:
    provider: ProviderId
    envelope: Envelope = field(repr=False)


@dataclass(frozen=True)
class ExtractedResponse:
    """Provider-selected content; not finite parsed JSON, prose or role-domain admission.

    Empty content is preserved, distinct from no extraction. UsageDocument is private
    external wire evidence, not the canonical typed metrics below. Optional metrics
    mean unavailable, not zero; no inferred hit/miss relationship shared by providers.
    """

    content: ProviderContent = field(repr=False)
    usage: UsageDocument | None = field(repr=False)
    cache_hit_tokens: TokenCount | None
    cache_miss_tokens: TokenCount | None


class Extractor(Protocol):
    @property
    def name(self) -> ProviderId: ...

    def extract(self, envelope: Envelope) -> ExtractedResponse:
        """Pure provider envelope/terminal/refusal interpretation, no I/O or mutation.

        JSON/SSE framing alone does not confirm final content. A DoneSignal by itself
        is not sufficient evidence of a streaming provider's completed result. Honor
        actual provider rules; invalid envelope raises ExtractionError(invalid_envelope).
        The OpenAI-style source checks first-choice message.content as str, not a
        universal finish_reason policy. Cache integers reject bool/negative values.
        """
        ...


type ErrorCode = Literal[
    "provider_mismatch",
    "invalid_envelope",
    "json_payload",
    "missing_key",
    "internal",
]


class ExtractionError(ValueError):
    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code)
        self.code = code


class ExtractionResultError(RuntimeError):
    """Private callback result retained after internal confirmation/materialization failure."""

    def __init__(self, initial: Input, extracted: ExtractedResponse) -> None:
        super().__init__("Provider extraction result failed")
        self.initial = initial
        self.extracted = extracted
        self.retryable: Literal[False] = False
