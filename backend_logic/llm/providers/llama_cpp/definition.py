from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal, Self

import httpx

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
    ClientRelativeEndpoint,
    MessageError,
    PreparationError,
    PreparedRequest,
)
from ...request.messages.verify.contracts import Input as MessageVerification
from ...request.messages.verify.run import run as verify_messages
from ...response.extract.contracts import ExtractedResponse
from ...target.contracts import ApiBase, EffectiveTarget, TargetConfiguration
from ...transport.envelope.contracts import Output as Envelope
from ..chat.response.contracts import Input as ResponseInput
from ..chat.response.run import run as extract_response
from ..endpoint.contracts import EndpointError, Local
from ..endpoint.contracts import Input as EndpointInput
from ..endpoint.run import run as admit_endpoint
from .prepare.run import run as prepare_request


@dataclass(frozen=True)
class Extension:
    thinking_enabled: Literal[False] = field(default=False, init=False)

    def snapshot(self) -> Self:
        return type(self)()

    def encode_fields(self) -> dict[str, JsonValue]:
        # Source config keeps no llama-specific fields; call overrides are independent.
        return {}


@dataclass(frozen=True)
class Provider:
    @property
    def name(self) -> ProviderId:
        return ProviderId("llama_cpp")

    @property
    def model_required(self) -> bool:
        return False

    @property
    def secret_fields(self) -> tuple[SecretName, ...]:
        return ()

    @property
    def requires_secret_when_active(self) -> bool:
        return False

    def default_document(self) -> JsonValue:
        """Fresh source-backed external defaults; config admission still rejects empty base."""
        return {
            "api_base": "http://localhost:8888/v1",
            "model": "",
            "context_max": 98304,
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
        """Return empty owned extension, ignore unowned extras like source; no common mutation."""
        return Extension()

    def validate_endpoint(self, api_base: str) -> None:
        admit_endpoint(EndpointInput(ApiBase(api_base), Local()))

    def prepare(self, initial: AdapterInput) -> PreparedRequest:
        return prepare_request(initial)

    def verify(self, prepared: PreparedRequest, *, target: EffectiveTarget) -> None:
        """Coherence without rebuilding: target/model/messages/budget/destination/json envelope.

        Require stream False and cache_prompt boolean when present, preserving absence
        or False in Recorded. Fresh sets True. response_format absent/text/object/
        json_schema with name/schema object. No invented strict key. Thinking override
        is unused by source llama wire; preserve opaque Recorded extras without mutation.
        Mismatch raises fixed PreparationError, never silently adapting an archive.
        """
        if target.provider != self.name or prepared.target != target:
            raise PreparationError("inconsistent_request")
        try:
            self.validate_endpoint(target.api_base)
        except EndpointError:
            raise PreparationError("inconsistent_request") from None
        destination = (
            AbsoluteEndpoint(target.api_base.rstrip("/") + "/chat/completions")
            if target.api_base
            else ClientRelativeEndpoint("/v1/chat/completions")
        )
        if prepared.destination != destination:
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
            or ("cache_prompt" in body and type(body["cache_prompt"]) is not bool)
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
        """Validate effective provider/endpoint; no auth/refresh/I/O or invented host."""
        if initial.target.provider != self.name:
            raise ResolutionError()
        try:
            self.validate_endpoint(initial.target.api_base)
        except EndpointError:
            raise ResolutionError() from None
        return Credentials({}, (), False)

    def extract(self, envelope: Envelope) -> ExtractedResponse:
        return extract_response(ResponseInput(envelope, "llama_cpp"))
