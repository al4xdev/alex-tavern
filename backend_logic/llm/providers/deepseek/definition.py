from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal, Self

import httpx

from backend_logic.runtime.config.contracts import ConfigError
from backend_logic.runtime.config.providers.contracts import (
    ProviderId,
    ProviderSettings,
    SecretName,
)
from backend_logic.storage.files import JsonValue

from ...credentials.contracts import Credentials, ResolutionError
from ...request.contracts import (
    AbsoluteEndpoint,
    AdapterInput,
    MessageError,
    PreparationError,
    PreparedRequest,
)
from ...request.messages.verify.contracts import Input as MessageVerification
from ...request.messages.verify.run import run as verify_messages
from ...response.extract.contracts import ExtractedResponse
from ...target.contracts import ApiBase, EffectiveTarget, ModelName, TargetConfiguration
from ...transport.envelope.contracts import Output as Envelope
from ..chat.response.contracts import Input as ResponseInput
from ..chat.response.run import run as extract_response
from ..endpoint.contracts import Cloud, EndpointError
from ..endpoint.contracts import Input as EndpointInput
from ..endpoint.run import run as admit_endpoint
from .prepare.run import run as prepare_request


@dataclass(frozen=True)
class Extension:
    thinking_enabled: Literal[True] = field(default=True, init=False)

    def snapshot(self) -> Self:
        return type(self)()

    def encode_fields(self) -> dict[str, JsonValue]:
        return {"thinking_enabled": self.thinking_enabled}


@dataclass(frozen=True)
class Provider:
    """Stateless concrete resource implementing existing config/request/auth/extraction ports.

    No global registry, live config lookup, client ownership or implicit tokenizer.
    A runtime owner still selects and holds a coherent provider/model resource lease.
    """

    @property
    def name(self) -> ProviderId:
        return ProviderId("deepseek")

    @property
    def model_choices(self) -> tuple[ModelName, ...]:
        return (ModelName("deepseek-v4-flash"), ModelName("deepseek-v4-pro"))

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
        """Fresh source-backed external config defaults, admitted by core's normal codec."""
        return {
            "api_base": "https://api.deepseek.com",
            "api_key": "",
            "model": "deepseek-v4-flash",
            "thinking_enabled": True,
            "context_max": 524288,
            "max_tokens_narrator": 24576,
            "narrator_min_words": 150,
            "character_max_sentences": 3,
            "max_tokens_character": 12288,
            "summarizer_max_tokens": 2048,
            "llm_timeout_seconds": 60.0,
        }

    def admit_extension(
        self, document: Mapping[str, JsonValue], *, common: ProviderSettings
    ) -> Extension:
        """Require thinking_enabled exactly True (not int1); ignore unowned input fields.

        Source forced config policy, NOT a restriction on effective per-call override.
        Preserve common fields; fixed ConfigError(invalid_extension, name) on failure.
        """
        if document.get("thinking_enabled") is not True:
            raise ConfigError("invalid_extension", self.name)
        return Extension()

    def validate_endpoint(self, api_base: str) -> None:
        admit_endpoint(EndpointInput(ApiBase(api_base), Cloud(("api.deepseek.com",))))

    def prepare(self, initial: AdapterInput) -> PreparedRequest:
        return prepare_request(initial)

    def verify(self, prepared: PreparedRequest, *, target: EffectiveTarget) -> None:
        """Validate identity, endpoint, exact role/content metadata, int budget, JSON mode.

        Never re-adapt/rebuild or discard opaque Recorded body fields. Require stream
        exactly False and thinking.type coherent. The 8192 floor applies only to Fresh
        adaptation, not to explicitly edited positive Recorded budgets. response_format
        absent/text/json_object only. Other request fields (e.g. reasoning_effort) are
        opaque replay data, not fixed by target. Fixed PreparationError on mismatch.
        """
        if target.provider != self.name or prepared.target != target:
            raise PreparationError("inconsistent_request")
        try:
            self.validate_endpoint(target.api_base)
        except EndpointError:
            raise PreparationError("inconsistent_request") from None
        if prepared.destination != AbsoluteEndpoint(
            target.api_base.rstrip("/") + "/chat/completions"
        ):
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
        thinking = body.get("thinking")
        if (
            type(target.thinking_enabled) is not bool
            or not isinstance(thinking, dict)
            or thinking.get("type") != ("enabled" if target.thinking_enabled else "disabled")
        ):
            raise PreparationError("inconsistent_request")
        if "response_format" in body:
            response_format = body["response_format"]
            if not isinstance(response_format, dict) or response_format.get("type") not in (
                "text",
                "json_object",
            ):
                raise PreparationError("inconsistent_request")

    async def resolve(
        self,
        initial: TargetConfiguration,
        *,
        client: httpx.AsyncClient,
        rejected: Credentials | None,
    ) -> Credentials:
        """Validate effective provider/endpoint; static admitted api_key, no I/O/refresh.

        Require api_key entry from config admission; empty entry yields no auth like
        source (active config separately rejects it). No mutation/exception secret text.
        """
        if initial.target.provider != self.name:
            raise ResolutionError()
        try:
            self.validate_endpoint(initial.target.api_base)
        except EndpointError:
            raise ResolutionError() from None
        secret = initial.secrets.get(SecretName("api_key"))
        if secret is None or not isinstance(secret.value, str):
            raise ResolutionError()
        key = secret.value
        return (
            Credentials({"Authorization": f"Bearer {key}"}, (key,), False)
            if key
            else Credentials({}, (), False)
        )

    def extract(self, envelope: Envelope) -> ExtractedResponse:
        return extract_response(ResponseInput(envelope, "deepseek"))
