from dataclasses import dataclass, field

from backend_logic.storage.files import JsonValue

from ..application.contracts import ApplicationSettings
from ..application.encode.contracts import Output as ApplicationFields
from ..providers.contracts import ProviderId, Registry


@dataclass
class Container:
    input: Registry | None = None
    application: ApplicationSettings | None = None
    fields: ApplicationFields | None = None
    active_provider: ProviderId | None = None
    provider_documents: dict[ProviderId, JsonValue] = field(default_factory=dict, repr=False)
