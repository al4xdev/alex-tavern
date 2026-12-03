from dataclasses import dataclass, field

from ..application.encode.contracts import Output as ApplicationFields
from ..contracts import Configuration
from ..providers.contracts import ProviderId
from .provider.contracts import PrivateProviderDocument


@dataclass
class Container:
    input: Configuration | None = field(default=None, repr=False)
    application: ApplicationFields | None = None
    providers: dict[ProviderId, PrivateProviderDocument] = field(default_factory=dict, repr=False)
