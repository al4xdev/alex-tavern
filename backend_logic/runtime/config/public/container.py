from dataclasses import dataclass, field
from typing import Literal

from ..application.encode.contracts import Output as ApplicationFields
from ..contracts import Configuration
from ..providers.contracts import ProviderId
from .contracts import Output
from .provider.contracts import PublicProviderDocument


@dataclass
class Container:
    input: Configuration | None = None
    application: ApplicationFields | None = None
    providers: dict[ProviderId, PublicProviderDocument] = field(default_factory=dict)
    document: Output | None = None
    public_admitted: Literal[True] | None = None
