from dataclasses import dataclass, field
from typing import Literal

from .application.contracts import ApplicationSettings
from .providers.contracts import ProviderId, ProviderRecord


@dataclass
class Configuration:
    """Admitted schema2 configuration, not evidence of persistence or live authentication."""

    schema_version: Literal[2]
    application: ApplicationSettings
    active_provider: ProviderId
    providers: dict[ProviderId, ProviderRecord] = field(repr=False)


type ErrorCode = Literal[
    "invalid_document",
    "unknown_provider",
    "invalid_registry",
    "invalid_provider",
    "endpoint_rejected",
    "invalid_extension",
    "invalid_secret",
    "active_secret_required",
    "unsafe_public_projection",
]


class ConfigError(ValueError):
    """`code` is the stable classification; `message` is the owner-facing source text
    (src/config.py ConfigValidationError wording), never a secret value."""

    def __init__(
        self, code: ErrorCode, provider: ProviderId | None = None, message: str | None = None
    ) -> None:
        super().__init__(code if message is None else message)
        self.code = code
        self.provider = provider
