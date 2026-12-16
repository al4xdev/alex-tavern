from dataclasses import dataclass, field
from typing import Literal

from backend_logic.storage.files import JsonValue

from ..application.contracts import ApplicationSettings
from ..providers.contracts import ProviderId, ProviderRecord


@dataclass
class Container:
    input: JsonValue = None
    document: dict[str, JsonValue] | None = None
    application: ApplicationSettings | None = None
    provider_documents: dict[str, JsonValue] | None = None
    active_provider: ProviderId | None = None
    providers: dict[ProviderId, ProviderRecord] = field(default_factory=dict)
    active_secrets_admitted: Literal[True] | None = None
