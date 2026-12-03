from copy import deepcopy
from typing import Self

from backend_logic.runtime.config.providers.contracts import TokenCount
from backend_logic.storage.files import JsonValue

from ....response.extract.contracts import (
    ExtractedResponse,
    ExtractionError,
    ProviderContent,
    UsageDocument,
)
from ....transport.envelope.contracts import JsonEnvelope
from .container import Container
from .contracts import Input


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Input) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def read_content(self) -> Self:
        """Require JsonEnvelope object, nonempty choices, first object/message/content str.

        Preserve empty string; ignore later choices/finish_reason/refusal like source.
        No SSE or universal DONE/stop policy. Fixed ExtractionError(invalid_envelope).
        Set document and content; never promote malformed candidates or mutate input.
        """
        initial = self.container.input
        if initial is None:
            raise RuntimeError("Chat extraction requires input")
        envelope = initial.envelope
        if not isinstance(envelope, JsonEnvelope) or not isinstance(envelope.value, dict):
            raise ExtractionError("invalid_envelope")
        document = envelope.value
        choices = document.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ExtractionError("invalid_envelope")
        first = choices[0]
        if not isinstance(first, dict):
            raise ExtractionError("invalid_envelope")
        message = first.get("message")
        if not isinstance(message, dict):
            raise ExtractionError("invalid_envelope")
        content = message.get("content")
        if not isinstance(content, str):
            raise ExtractionError("invalid_envelope")
        self.container.document = document
        self.container.content = ProviderContent(content)
        return self

    def read_usage(self) -> Self:
        """Copy object usage including empty object; other/absent usage means None.

        Raw external wire only. Set usage_read, preserve all unknown usage members.
        """
        if self.container.document is None or self.container.content is None:
            raise RuntimeError("Usage requires confirmed content")
        raw = self.container.document.get("usage")
        self.container.usage = UsageDocument(deepcopy(raw)) if isinstance(raw, dict) else None
        self.container.usage_read = True
        return self

    def read_cache(self) -> Self:
        """Read nonnegative integer metrics, excluding bool; missing/invalid is unavailable.

        DeepSeek independent prompt_cache_hit_tokens/prompt_cache_miss_tokens.
        llama_cpp hit from prompt_tokens_details.cached_tokens; miss prompt_tokens-hit
        only with both valid and prompt>=hit. Never infer missing data as zero.
        Set metrics_read. No tokenizer, latency measurement or narrative processing.
        """
        initial = self.container.input
        if initial is None or self.container.content is None or not self.container.usage_read:
            raise RuntimeError("Cache metrics require completed usage extraction")
        usage = self.container.usage
        if initial.cache == "deepseek":
            self.container.cache_hit = _metric(
                usage.get("prompt_cache_hit_tokens") if usage is not None else None
            )
            self.container.cache_miss = _metric(
                usage.get("prompt_cache_miss_tokens") if usage is not None else None
            )
        elif initial.cache == "llama_cpp":
            details = usage.get("prompt_tokens_details") if usage is not None else None
            hit = _metric(details.get("cached_tokens") if isinstance(details, dict) else None)
            prompt = _metric(usage.get("prompt_tokens") if usage is not None else None)
            self.container.cache_hit = hit
            self.container.cache_miss = (
                TokenCount(prompt - hit)
                if prompt is not None and hit is not None and prompt >= hit
                else None
            )
        else:
            raise RuntimeError("Unknown chat cache policy")
        self.container.metrics_read = True
        return self

    def materialize(self) -> ExtractedResponse:
        if (
            self.container.content is None
            or not self.container.usage_read
            or not self.container.metrics_read
        ):
            raise RuntimeError("Chat extraction requires confirmed content and metrics")
        return ExtractedResponse(
            self.container.content,
            self.container.usage,
            self.container.cache_hit,
            self.container.cache_miss,
        )


def _metric(value: JsonValue) -> TokenCount | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return TokenCount(value)
