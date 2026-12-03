"""Test-only ready provider composition; configuration admission is outside these fixtures."""

from collections.abc import Mapping
from dataclasses import dataclass

import httpx

from backend_logic.llm.credentials.contracts import Credentials, Resolver
from backend_logic.llm.request.contracts import Adapter, AdapterInput, PreparedRequest
from backend_logic.llm.response.extract.contracts import ExtractedResponse, Extractor
from backend_logic.llm.target.contracts import EffectiveTarget, EndpointPolicy, TargetConfiguration
from backend_logic.llm.transport.envelope.contracts import Output as Envelope
from backend_logic.runtime.config.providers.contracts import (
    ProviderExtension,
    ProviderId,
    ProviderSettings,
    SecretName,
)
from backend_logic.storage.files import JsonValue


@dataclass
class ProviderFake:
    policy: EndpointPolicy
    adapter: Adapter
    resolver: Resolver
    extractor: Extractor
    preparations: int = 0

    @property
    def name(self) -> ProviderId:
        return self.policy.name

    @property
    def model_required(self) -> bool:
        raise AssertionError("Logical call must not read configuration admission policy")

    @property
    def secret_fields(self) -> tuple[SecretName, ...]:
        raise AssertionError("Logical call must use admitted configured secrets")

    @property
    def requires_secret_when_active(self) -> bool:
        raise AssertionError("Logical call must not activate configuration")

    def default_document(self) -> JsonValue:
        raise AssertionError("Logical call must not default configuration")

    def admit_extension(
        self, document: Mapping[str, JsonValue], *, common: ProviderSettings
    ) -> ProviderExtension:
        raise AssertionError("Logical call must not readmit configuration")

    def validate_endpoint(self, api_base: str) -> None:
        self.policy.validate_endpoint(api_base)

    def prepare(self, initial: AdapterInput) -> PreparedRequest:
        self.preparations += 1
        return self.adapter.prepare(initial)

    def verify(self, prepared: PreparedRequest, *, target: EffectiveTarget) -> None:
        self.adapter.verify(prepared, target=target)

    async def resolve(
        self,
        config: TargetConfiguration,
        *,
        client: httpx.AsyncClient,
        rejected: Credentials | None,
    ) -> Credentials:
        return await self.resolver.resolve(config, client=client, rejected=rejected)

    def extract(self, envelope: Envelope) -> ExtractedResponse:
        return self.extractor.extract(envelope)
