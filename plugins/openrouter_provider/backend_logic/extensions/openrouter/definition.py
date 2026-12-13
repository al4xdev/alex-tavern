from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal, Self

import httpx

from backend_logic.llm.credentials.contracts import Credentials, ResolutionError
from backend_logic.llm.providers.chat.response.contracts import Input as ResponseInput
from backend_logic.llm.providers.chat.response.run import run as extract_chat
from backend_logic.llm.providers.endpoint.contracts import Cloud, EndpointError
from backend_logic.llm.providers.endpoint.contracts import Input as EndpointInput
from backend_logic.llm.providers.endpoint.run import run as admit_endpoint
from backend_logic.llm.request.contracts import (
    AbsoluteEndpoint,
    AdapterInput,
    MessageError,
    PreparationError,
    PreparedRequest,
)
from backend_logic.llm.request.messages.verify.contracts import Input as MessageVerification
from backend_logic.llm.request.messages.verify.run import run as verify_messages
from backend_logic.llm.response.extract.contracts import ExtractedResponse
from backend_logic.llm.target.contracts import ApiBase, EffectiveTarget, TargetConfiguration
from backend_logic.llm.transport.envelope.contracts import Output as Envelope
from backend_logic.runtime.config.contracts import ConfigError
from backend_logic.runtime.config.providers.contracts import (
    ProviderId,
    ProviderSettings,
    SecretName,
)
from backend_logic.storage.files import JsonValue

from .prepare.destination import completion_url
from .prepare.run import run as prepare_request


@dataclass(frozen=True)
class Extension:
    # Source forced setting: OpenRouter runs without reasoning.
    thinking_enabled: Literal[False] = field(default=False, init=False)

    def snapshot(self) -> Self:
        return type(self)()

    def encode_fields(self) -> dict[str, JsonValue]:
        return {"thinking_enabled": False}


@dataclass(frozen=True)
class Provider:
    """Stateless OpenRouter implementation of the config/request/auth/extraction ports."""

    @property
    def name(self) -> ProviderId:
        return ProviderId("openrouter")

    @property
    def model_required(self) -> bool:
        return True

    @property
    def secret_fields(self) -> tuple[SecretName, ...]:
        return (SecretName("api_key"),)

    @property
    def requires_secret_when_active(self) -> bool:
        return True

    def default_document(self) -> JsonValue:
        return {
            "api_base": "https://openrouter.ai/api/v1",
            "api_key": "",
            "model": "deepseek/deepseek-chat",
            "thinking_enabled": False,
            "context_max": 131072,
            "max_tokens_narrator": 24576,
            "narrator_min_words": 150,
            "character_max_sentences": 3,
            "max_tokens_character": 12288,
            "summarizer_max_tokens": 2048,
            "llm_timeout_seconds": 90.0,
        }

    def admit_extension(
        self, document: Mapping[str, JsonValue], *, common: ProviderSettings
    ) -> Extension:
        """`thinking_enabled` is absent or exactly False (forced setting); other keys ignored."""
        if document.get("thinking_enabled", False) is not False:
            raise ConfigError("invalid_extension", self.name)
        return Extension()

    def validate_endpoint(self, api_base: str) -> None:
        # HTTPS to openrouter.ai only: a stored key never goes to another host.
        admit_endpoint(EndpointInput(ApiBase(api_base), Cloud(("openrouter.ai",))))

    def prepare(self, initial: AdapterInput) -> PreparedRequest:
        return prepare_request(initial)

    def verify(self, prepared: PreparedRequest, *, target: EffectiveTarget) -> None:
        """Coherence without rebuilding: target, endpoint, model, messages, budget, format.

        Thinking is not on the OpenRouter wire (the source adapter ignored it), so a
        recorded target's flag is not compared with the body.
        """
        if target.provider != self.name or prepared.target != target:
            raise PreparationError("inconsistent_request")
        try:
            self.validate_endpoint(target.api_base)
        except EndpointError:
            raise PreparationError("inconsistent_request") from None
        if prepared.destination != AbsoluteEndpoint(completion_url(target.api_base)):
            raise PreparationError("inconsistent_request")
        body = prepared.body
        budget = body.get("max_tokens")
        if (
            body.get("model") != target.model
            or type(budget) is not int
            or budget <= 0
            or type(prepared.output_tokens) is not int
            or prepared.output_tokens != budget
            or prepared.envelope != "json"
            or body.get("stream") is not False
        ):
            raise PreparationError("inconsistent_request")
        try:
            verify_messages(MessageVerification(prepared.effective_messages, body.get("messages")))
        except MessageError:
            raise PreparationError("inconsistent_request") from None
        if "response_format" in body:
            response_format = body["response_format"]
            if not isinstance(response_format, dict):
                raise PreparationError("inconsistent_request")
            mode = response_format.get("type")
            if mode == "json_schema":
                schema = response_format.get("json_schema")
                if not isinstance(schema, dict) or not isinstance(schema.get("schema"), dict):
                    raise PreparationError("inconsistent_request")
            elif mode not in ("text", "json_object"):
                raise PreparationError("inconsistent_request")

    async def resolve(
        self,
        initial: TargetConfiguration,
        *,
        client: httpx.AsyncClient,
        rejected: Credentials | None,
    ) -> Credentials:
        """Static admitted api_key; no I/O and no refresh (a 401 is final).

        An empty key yields no Authorization, like the source; activating the provider
        without a key is refused by config admission (`requires_secret_when_active`).
        """
        if initial.target.provider != self.name:
            raise ResolutionError()
        try:
            self.validate_endpoint(initial.target.api_base)
        except EndpointError:
            raise ResolutionError() from None
        secret = initial.secrets.get(SecretName("api_key"))
        if secret is None:
            raise ResolutionError()
        key = secret.value
        if not key:
            return Credentials({}, (), False)
        return Credentials(
            {
                "Authorization": f"Bearer {key}",
                # OpenRouter app attribution headers (source values); not secrets.
                "HTTP-Referer": "https://github.com/al4xdev/alex-tavern",
                "X-Title": "Alex Tavern",
            },
            (key,),
            False,
        )

    def extract(self, envelope: Envelope) -> ExtractedResponse:
        # Strict first-choice `message.content` read shared with the built-in chat
        # providers. The source OpenRouter adapter reported no cache metrics, so the
        # metrics that read computes are dropped: unavailable, never inferred.
        extracted = extract_chat(ResponseInput(envelope, "llama_cpp"))
        return ExtractedResponse(extracted.content, extracted.usage, None, None)
