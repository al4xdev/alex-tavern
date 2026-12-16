from dataclasses import dataclass, field
from typing import Literal, NewType, Protocol

from backend_logic.runtime.config.active.request.contracts import RequestDefaults
from backend_logic.runtime.config.application.contracts import ApplicationSettings
from backend_logic.runtime.config.providers.contracts import (
    ProviderExtension,
    ProviderId,
    ProviderSettings,
    Secret,
    SecretName,
)

ModelName = NewType("ModelName", str)
ApiBase = NewType("ApiBase", str)


@dataclass
class Input:
    defaults: RequestDefaults = field(repr=False)
    model: ModelName = field(repr=False)
    api_base: ApiBase = field(repr=False)
    thinking_enabled: bool


@dataclass(frozen=True)
class EffectiveTarget:
    provider: ProviderId
    model: ModelName = field(repr=False)
    api_base: ApiBase = field(repr=False)
    thinking_enabled: bool


@dataclass
class TargetConfiguration:
    """Private request context. Authorization MUST use target, never configured policy defaults.

    settings.model/api_base match target after binding. configured_extension preserves
    other adapter data; its stored thinking policy is NOT the effective thinking override.
    No grant/model entitlement or payload-target consistency has been admitted yet.
    """

    target: EffectiveTarget
    application: ApplicationSettings = field(repr=False)
    settings: ProviderSettings = field(repr=False)
    secrets: dict[SecretName, Secret] = field(repr=False)
    configured_extension: ProviderExtension = field(repr=False)


class EndpointPolicy(Protocol):
    @property
    def name(self) -> ProviderId: ...

    def validate_endpoint(self, api_base: str) -> None:
        """Pure endpoint policy; no credential lookup, DNS or dispatch."""
        ...


type ErrorCode = Literal["provider_mismatch", "endpoint_rejected", "inconsistent_target"]


class TargetError(ValueError):
    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code)
        self.code = code
