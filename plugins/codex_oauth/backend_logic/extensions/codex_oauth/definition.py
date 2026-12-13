from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Literal, Self

import httpx

from backend_logic.llm.credentials.contracts import (
    CredentialRejectedError,
    Credentials,
    ResolutionError,
)
from backend_logic.llm.providers.endpoint.contracts import EndpointError
from backend_logic.llm.request.contracts import (
    AbsoluteEndpoint,
    AdapterInput,
    Message,
    MessageError,
    PreparationError,
    PreparedRequest,
    RoleField,
)
from backend_logic.llm.request.messages.verify.contracts import Input as MessageVerification
from backend_logic.llm.request.messages.verify.run import run as verify_messages
from backend_logic.llm.response.extract.contracts import ExtractedResponse
from backend_logic.llm.target.contracts import EffectiveTarget, TargetConfiguration
from backend_logic.llm.transport.envelope.contracts import Output as Envelope
from backend_logic.runtime.config.contracts import ConfigError
from backend_logic.runtime.config.providers.contracts import (
    ProviderId,
    ProviderSettings,
    SecretName,
)
from backend_logic.storage.files import JsonValue

from . import managers
from .contracts import BASE_URL, CatalogRejectedError, OAuthError
from .extract.run import run as extract_response
from .oauth.manager import OAuthManager
from .prepare.run import run as prepare_request


@dataclass(frozen=True)
class Extension:
    # Source forced setting: reasoning settings are not calibrated for this plan route.
    thinking_enabled: Literal[False] = field(default=False, init=False)

    def snapshot(self) -> Self:
        return type(self)()

    def encode_fields(self) -> dict[str, JsonValue]:
        return {"thinking_enabled": False}


@dataclass(frozen=True)
class Provider:
    """ChatGPT-plan Responses over Sign in with ChatGPT; grants live only in the manager.

    No secret field exists, so there is no API-key fallback. Disconnected defaults stay valid
    while another provider is active; the resolver requires a model of the account catalog.
    The requested output budgets are retained as evidence, never sent (see `prepare`).
    """

    manager: Callable[[], OAuthManager] = field(default=managers.current, repr=False)

    @property
    def name(self) -> ProviderId:
        return ProviderId("codex_oauth")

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
        return {
            "api_base": BASE_URL,
            "model": "",
            "thinking_enabled": False,
            "context_max": 131072,
            "max_tokens_narrator": 8192,
            "max_tokens_character": 4096,
            "summarizer_max_tokens": 2048,
            "narrator_min_words": 150,
            "character_max_sentences": 3,
            "llm_timeout_seconds": 120.0,
        }

    def admit_extension(
        self, document: Mapping[str, JsonValue], *, common: ProviderSettings
    ) -> Extension:
        """`thinking_enabled` is absent or exactly False (forced setting)."""
        if document.get("thinking_enabled", False) is not False:
            raise ConfigError("invalid_extension", self.name)
        return Extension()

    def validate_endpoint(self, api_base: str) -> None:
        # Only the fixed public Responses endpoint; a grant never goes elsewhere.
        if api_base.rstrip("/") != BASE_URL:
            raise EndpointError()

    def prepare(self, initial: AdapterInput) -> PreparedRequest:
        return prepare_request(initial)

    def verify(self, prepared: PreparedRequest, *, target: EffectiveTarget) -> None:
        """Coherence of a fresh or recorded body without rebuilding it.

        A recorded body cannot carry an output cap override: the route accepts none.
        """
        if target.provider != self.name or prepared.target != target:
            raise PreparationError("inconsistent_request")
        try:
            self.validate_endpoint(target.api_base)
        except EndpointError:
            raise PreparationError("inconsistent_request") from None
        if prepared.destination != AbsoluteEndpoint(f"{BASE_URL}/responses"):
            raise PreparationError("inconsistent_request")
        body = prepared.body
        if (
            target.thinking_enabled
            or not target.model
            or body.get("model") != target.model
            or type(prepared.output_tokens) is not int
            or prepared.output_tokens <= 0
            or prepared.envelope != "sse"
            or body.get("stream") is not True
            or body.get("store") is not False
            or any(key in body for key in ("messages", "max_tokens", "max_output_tokens"))
        ):
            raise PreparationError("inconsistent_request")
        for message in prepared.effective_messages:
            role = (
                message.role
                if isinstance(message, Message)
                else next(
                    (item.value for item in message.fields if isinstance(item, RoleField)), None
                )
            )
            if role == "system":
                raise PreparationError("inconsistent_request")
        try:
            verify_messages(MessageVerification(prepared.effective_messages, body.get("input")))
        except MessageError:
            raise PreparationError("inconsistent_request") from None
        if "text" in body:
            text = body["text"]
            text_format = text.get("format") if isinstance(text, dict) else None
            if not isinstance(text_format, dict):
                raise PreparationError("inconsistent_request")
            mode = text_format.get("type")
            if mode == "json_schema":
                if not isinstance(text_format.get("name"), str) or not isinstance(
                    text_format.get("schema"), dict
                ):
                    raise PreparationError("inconsistent_request")
            elif mode != "json_object":
                raise PreparationError("inconsistent_request")

    async def resolve(
        self,
        initial: TargetConfiguration,
        *,
        client: httpx.AsyncClient,
        rejected: Credentials | None,
    ) -> Credentials:
        """Current grant (rotated if `rejected` is its generation) after a catalog check.

        A catalog 401 is CredentialRejectedError so the logical call spends its one
        recovery on it; there is no hidden retry here. The model must be in the catalog.
        """
        if initial.target.provider != self.name:
            raise ResolutionError()
        try:
            self.validate_endpoint(initial.target.api_base)
        except EndpointError:
            raise ResolutionError() from None
        manager = self.manager()
        previous = (
            rejected.headers.get("Authorization", "").removeprefix("Bearer ")
            if rejected is not None
            else None
        )
        try:
            grant = await manager.access(client, previous)
            sensitive = grant.sensitive_values()
            if rejected is not None:
                sensitive += rejected.sensitive_values
            try:
                models = await manager.authorized_models(client, grant=grant)
            except CatalogRejectedError as error:
                raise CredentialRejectedError(
                    Credentials(
                        {"Authorization": f"Bearer {error.grant.access_token}"},
                        error.grant.sensitive_values() + sensitive,
                        True,
                    )
                ) from None
        except OAuthError:
            raise ResolutionError() from None
        if not any(model.id == initial.target.model for model in models):
            raise ResolutionError()
        return Credentials({"Authorization": f"Bearer {grant.access_token}"}, sensitive, True)

    def extract(self, envelope: Envelope) -> ExtractedResponse:
        return extract_response(envelope)
